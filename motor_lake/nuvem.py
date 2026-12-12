"""Espelho do lake publicado em nuvem (S3/MinIO ou ADLS Gen2/Azure Blob).

Antes, ``DATALAKE_PASTA=s3://bucket/lake`` virava uma pasta LOCAL chamada
``s3:/bucket/lake`` em silêncio: a pessoa achava que os dados estavam na
nuvem e eles estavam no disco (podendo até ir para o Git). Agora endereço
de nuvem no ``DATALAKE_PASTA`` é recusado nomeando o caminho certo, e o
espelho é declarado à parte no ``.env``:

.. code-block:: text

    DATALAKE_NUVEM=s3://meu-bucket/lake          # ou abfss://container@conta.dfs.core.windows.net/lake
    # credencial só pelo ambiente do provedor (AWS_* / AZURE_*), nunca no YAML

Consistência (arquivo parcial/latência): cada publicação sobe para uma
pasta de versão nova (``<prefixo>/versoes/<id>/...``), confere o tamanho
de cada objeto e só no fim troca o ``_manifesto.json`` — o ponteiro para
a versão vigente, com hash de cada arquivo. Queda no meio deixa a versão
anterior intacta e apontada; quem lê segue o manifesto, nunca lista a
pasta. Erro transitório (rede/latência) tenta de novo com espera.
A versão anterior é mantida (volta atrás trocando o manifesto); as mais
antigas são limpas.

Concorrência: a troca do manifesto é condicional (ETag — ``IfMatch`` no
S3, ``If-Not-Modified`` no Azure). Se outra publicação trocou o
manifesto enquanto esta subia os arquivos, esta NÃO sobrescreve a
vencedora com conteúdo possivelmente mais velho: para nomeando o
conflito e a versão vencedora continua apontada e intacta (rodar de
novo publica o conteúdo local atual). A limpeza só apaga versão mais
antiga que a anterior mantida — nunca a de uma publicação simultânea
mais nova, que ainda vai trocar o manifesto. Cada projeto espelha no
seu subprefixo (``<prefixo>/<projeto>/``): antes, dois projetos no
mesmo ``DATALAKE_NUVEM`` dividiam manifesto e um apagava o espelho do
outro.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from motor_lake.caminhos import RAIZ_PROJETO


# formato do _manifesto.json; leitor aceita o antigo (sem o campo,
# 'atual' no lugar de 'versao', arquivos em lista) normalizando em
# memória — upgrade não perde o rollback nem reescreve o passado
VERSAO_FORMATO_MANIFESTO = 1


class ErroNuvem(Exception):
    """Espelho na nuvem não pôde ser publicado (mensagem para o usuário)."""


class _ConflitoManifesto(Exception):
    """Outra publicação trocou o manifesto durante esta (ETag mudou)."""


class _CondicionalNaoSuportado(Exception):
    """Provedor/compatível sem escrita condicional: cai para conferir."""


def _env(nome: str) -> str | None:
    valor = os.getenv(nome)
    if valor:
        return valor
    try:
        from dotenv import dotenv_values
        return dotenv_values(RAIZ_PROJETO / ".env").get(nome) or None
    except ImportError:
        return None


def destino_nuvem(valor: str | None = None) -> dict | None:
    """Endereço declarado -> {provedor, recipiente, prefixo, conta?}.

    Sem declaração devolve None (espelho desligado); declaração quebrada
    é erro claro, nunca pasta local disfarçada."""
    bruto = (valor if valor is not None else _env("DATALAKE_NUVEM") or "")
    bruto = bruto.strip().strip('"').strip("'")
    if not bruto:
        return None
    if bruto.startswith("s3://"):
        resto = bruto[5:]
        recipiente, _, prefixo = resto.partition("/")
        if not recipiente:
            raise ErroNuvem("DATALAKE_NUVEM: falta o bucket em s3://bucket/prefixo")
        return {"provedor": "s3", "recipiente": recipiente,
                "prefixo": prefixo.strip("/"), "endereco": bruto}
    if bruto.startswith(("abfss://", "abfs://", "az://")):
        resto = bruto.split("://", 1)[1]
        autoridade, _, prefixo = resto.partition("/")
        recipiente, _, conta = autoridade.partition("@")
        conta = conta.split(".")[0] if conta else \
            (_env("AZURE_STORAGE_ACCOUNT_NAME") or "")
        if not recipiente or not conta:
            raise ErroNuvem(
                "DATALAKE_NUVEM: use abfss://container@conta.dfs.core."
                "windows.net/prefixo (ou az://container/prefixo com "
                "AZURE_STORAGE_ACCOUNT_NAME no .env)")
        return {"provedor": "azure", "recipiente": recipiente,
                "conta": conta, "prefixo": prefixo.strip("/"),
                "endereco": bruto}
    raise ErroNuvem(
        f"DATALAKE_NUVEM: endereço não reconhecido ({bruto!r}); use "
        "s3://bucket/prefixo ou abfss://container@conta.dfs.core.windows."
        "net/prefixo")


class _ClienteS3:
    """S3 de verdade (boto3); MinIO local entra por AWS_ENDPOINT_URL."""

    def __init__(self, destino):
        try:
            import boto3
        except ImportError as erro:
            raise ErroNuvem(
                "espelho S3 pede o boto3: pip install boto3 "
                "(está no requirements-fontes.txt)") from erro
        self.bucket = destino["recipiente"]
        self.s3 = boto3.client(
            "s3", endpoint_url=_env("AWS_ENDPOINT_URL") or None,
            region_name=destino.get("regiao") or None)

    def put(self, chave, dados: bytes, criptografia=None,
            retencao_legal=None, arquivamento=None):
        self.s3.put_object(Bucket=self.bucket, Key=chave, Body=dados,
                           **self._params_criptografia(criptografia),
                           **self._params_retencao_legal(retencao_legal),
                           **self._params_arquivamento(arquivamento))

    @staticmethod
    def _params_arquivamento(arquivamento):
        if not arquivamento:
            return {}
        from motor_lake.arquivamento import nome_no_provedor
        return {"StorageClass": nome_no_provedor(
            arquivamento["classe"], "s3")}

    def classe_objeto(self, chave, versao=None):
        params = {"Bucket": self.bucket, "Key": chave}
        if versao:
            params["VersionId"] = versao
        try:
            resp = self.s3.head_object(**params)
        except Exception:  # noqa: BLE001 - ausente vira None
            return None
        from motor_lake.arquivamento import classe_do_provedor
        restauracao = str(resp.get("Restore") or "")
        em_andamento = 'ongoing-request="true"' in restauracao
        ate = None
        if "expiry-date=" in restauracao and not em_andamento:
            ate = restauracao.split("expiry-date=", 1)[1] \
                .strip(' "')
        return {"classe": classe_do_provedor(
                    resp.get("StorageClass"), "s3"),
                "restauracao_em_andamento": em_andamento,
                "restaurado_ate": ate}

    def restaurar(self, chave, dias=7, velocidade="padrao",
                  versao=None):
        """Pede a restauração do objeto arquivado (cópia temporária)."""
        tier = {"expressa": "Expedited", "padrao": "Standard",
                "massa": "Bulk"}[velocidade]
        params = {"Bucket": self.bucket, "Key": chave,
                  "RestoreRequest": {
                      "Days": dias,
                      "GlacierJobParameters": {"Tier": tier}}}
        if versao:
            params["VersionId"] = versao
        self.s3.restore_object(**params)

    @staticmethod
    def _params_retencao_legal(retencao_legal):
        if not retencao_legal:
            return {}
        if retencao_legal.get("modo") == "legal_hold":
            return {"ObjectLockLegalHoldStatus": "ON"}
        modo = {"governanca": "GOVERNANCE",
                "conformidade": "COMPLIANCE"}[retencao_legal["modo"]]
        return {"ObjectLockMode": modo,
                "ObjectLockRetainUntilDate": retencao_legal["ate"]}

    def retencao_objeto(self, chave, versao=None):
        params = {"Bucket": self.bucket, "Key": chave}
        if versao:
            params["VersionId"] = versao
        try:
            resp = self.s3.head_object(**params)
        except Exception:  # noqa: BLE001 - ausente vira None
            return None
        return {"legal_hold":
                resp.get("ObjectLockLegalHoldStatus") == "ON",
                "modo": resp.get("ObjectLockMode"),
                "ate": resp.get("ObjectLockRetainUntilDate")}

    @staticmethod
    def _params_criptografia(criptografia):
        if not criptografia:
            return {}
        if criptografia.get("modo") == "kms":
            return {"ServerSideEncryption": "aws:kms",
                    "SSEKMSKeyId": criptografia["chave_id"]}
        return {"ServerSideEncryption": "AES256"}

    def criptografia_objeto(self, chave, versao=None):
        params = {"Bucket": self.bucket, "Key": chave}
        if versao:
            params["VersionId"] = versao
        try:
            resp = self.s3.head_object(**params)
        except Exception:  # noqa: BLE001 - ausente vira None
            return None
        sse = resp.get("ServerSideEncryption")
        if sse == "aws:kms":
            return {"modo": "kms",
                    "chave_id": resp.get("SSEKMSKeyId")}
        if sse:
            return {"modo": "provedor", "chave_id": None}
        return {"modo": "nenhuma", "chave_id": None}

    def get(self, chave) -> bytes | None:
        return self.get_etag(chave)[0]

    def get_etag(self, chave):
        try:
            resp = self.s3.get_object(Bucket=self.bucket, Key=chave)
            return resp["Body"].read(), resp.get("ETag")
        except self.s3.exceptions.NoSuchKey:
            return None, None

    def put_se_etag(self, chave, dados: bytes, etag, criptografia=None,
                    retencao_legal=None, arquivamento=None):
        """Troca só se ninguém mexeu desde a leitura (etag None = criar)."""
        condicao = {"IfMatch": etag} if etag else {"IfNoneMatch": "*"}
        try:
            self.s3.put_object(Bucket=self.bucket, Key=chave, Body=dados,
                               **condicao,
                               **self._params_criptografia(criptografia),
                               **self._params_retencao_legal(
                                   retencao_legal),
                               **self._params_arquivamento(
                                   arquivamento))
        except Exception as erro:  # noqa: BLE001 - código decide
            codigo = str((getattr(erro, "response", {}) or {})
                         .get("Error", {}).get("Code", ""))
            if codigo in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise _ConflitoManifesto(chave) from erro
            if codigo in ("NotImplemented", "InvalidArgument",
                          "InvalidRequest"):
                raise _CondicionalNaoSuportado(codigo) from erro
            raise

    def tamanho(self, chave) -> int | None:
        try:
            return self.s3.head_object(Bucket=self.bucket, Key=chave)["ContentLength"]
        except Exception:  # noqa: BLE001 - ausente vira None p/ conferência
            return None

    def listar(self, prefixo) -> list[str]:
        chaves, token = [], None
        while True:
            resp = self.s3.list_objects_v2(
                Bucket=self.bucket, Prefix=prefixo,
                **({"ContinuationToken": token} if token else {}))
            chaves += [o["Key"] for o in resp.get("Contents") or []]
            if not resp.get("IsTruncated"):
                return chaves
            token = resp["NextContinuationToken"]

    def apagar(self, chave):
        self.s3.delete_object(Bucket=self.bucket, Key=chave)

    def versoes(self, chave) -> list[dict]:
        """Versões do objeto (bucket versionado), mais nova primeiro.

        Delete marker entra como versão com ``apagado: True``: é ele que
        faz o objeto "sumir" sem apagar as versões anteriores."""
        resp = self.s3.list_object_versions(Bucket=self.bucket,
                                            Prefix=chave)
        saida = []
        for v in resp.get("Versions") or []:
            if v.get("Key") == chave:
                saida.append({"versao": v.get("VersionId"),
                              "apagado": False,
                              "atual": bool(v.get("IsLatest")),
                              "tamanho": v.get("Size")})
        for v in resp.get("DeleteMarkers") or []:
            if v.get("Key") == chave:
                saida.append({"versao": v.get("VersionId"),
                              "apagado": True,
                              "atual": bool(v.get("IsLatest")),
                              "tamanho": None})
        # a listagem já vem da mais nova para a mais antiga dentro de
        # cada lista; a atual (IsLatest) é quem manda na leitura comum
        saida.sort(key=lambda v: not v["atual"])
        return saida

    def get_versao(self, chave, versao) -> bytes | None:
        try:
            resp = self.s3.get_object(Bucket=self.bucket, Key=chave,
                                      VersionId=versao)
            return resp["Body"].read()
        except Exception as erro:  # noqa: BLE001 - código decide
            codigo = str((getattr(erro, "response", {}) or {})
                         .get("Error", {}).get("Code", ""))
            if codigo in ("NoSuchKey", "NoSuchVersion", "404",
                          "MethodNotAllowed"):
                # MethodNotAllowed = a versão é um delete marker
                return None
            raise

    def tamanho_versao(self, chave, versao) -> int | None:
        try:
            return self.s3.head_object(
                Bucket=self.bucket, Key=chave,
                VersionId=versao)["ContentLength"]
        except Exception:  # noqa: BLE001 - ausente/marker vira None
            return None


class _ClienteAzure:
    """ADLS Gen2 pelo endpoint Blob (mesmo recipiente, API de blob)."""

    def __init__(self, destino):
        try:
            from azure.storage.blob import BlobServiceClient
        except ImportError as erro:
            raise ErroNuvem(
                "espelho Azure pede o azure-storage-blob: pip install "
                "azure-storage-blob (está no requirements-fontes.txt)") from erro
        conexao = _env("AZURE_STORAGE_CONNECTION_STRING")
        if conexao:
            servico = BlobServiceClient.from_connection_string(conexao)
        else:
            chave = _env("AZURE_STORAGE_ACCOUNT_KEY")
            if not chave:
                raise ErroNuvem(
                    "espelho Azure sem credencial: defina "
                    "AZURE_STORAGE_CONNECTION_STRING ou "
                    "AZURE_STORAGE_ACCOUNT_KEY no .env")
            servico = BlobServiceClient(
                f"https://{destino['conta']}.blob.core.windows.net",
                credential=chave)
        self.container = servico.get_container_client(destino["recipiente"])

    def put(self, chave, dados: bytes, criptografia=None,
            retencao_legal=None, arquivamento=None):
        self.container.upload_blob(
            chave, dados, overwrite=True,
            **self._params_criptografia(criptografia),
            **self._params_arquivamento(arquivamento))
        if retencao_legal:
            self._aplicar_retencao_legal(chave, retencao_legal)

    @staticmethod
    def _params_arquivamento(arquivamento):
        if not arquivamento:
            return {}
        from motor_lake.arquivamento import nome_no_provedor
        return {"standard_blob_tier": nome_no_provedor(
            arquivamento["classe"], "azure")}

    def _props(self, chave, versao=None):
        """Propriedades do blob/versão declarada.

        SDK sem suporte a version_id NÃO cai para a versão atual em
        silêncio: conferir classe/retenção/criptografia da versão
        errada é atestar o objeto errado."""
        from azure.core.exceptions import ResourceNotFoundError
        try:
            cliente = self.container.get_blob_client(chave)
            try:
                return cliente.get_blob_properties(
                    **({"version_id": versao} if versao else {}))
            except TypeError as erro:
                raise ErroNuvem(
                    "nuvem Azure: o SDK instalado não sabe ler a "
                    f"versão declarada ({versao}) do objeto; "
                    "atualize o azure-storage-blob — conferir a "
                    "versão atual no lugar atestaria o objeto "
                    "errado") from erro
        except ResourceNotFoundError:
            return None

    def classe_objeto(self, chave, versao=None):
        props = self._props(chave, versao)
        if props is None:
            return None
        from motor_lake.arquivamento import classe_do_provedor
        status = str(getattr(props, "archive_status", "") or "")
        return {"classe": classe_do_provedor(
                    getattr(props, "blob_tier", None), "azure"),
                "restauracao_em_andamento":
                    "rehydrate-pending" in status,
                "restaurado_ate": None}

    def restaurar(self, chave, dias=7, velocidade="padrao",
                  versao=None):
        """Rehydrate do Archive: volta a Hot de forma permanente
        (diferente do S3, onde a restauração é cópia temporária).
        Com versão declarada, restaura AQUELA versão — antes
        ignorava a versão e reidratava a atual, deixando a foto
        declarada arquivada."""
        try:
            cliente = self.container.get_blob_client(
                chave, **({"version_id": versao} if versao else {}))
        except TypeError as erro:
            raise ErroNuvem(
                "nuvem Azure: o SDK instalado não sabe restaurar "
                f"a versão declarada ({versao}); atualize o "
                "azure-storage-blob — restaurar a versão atual no "
                "lugar não libera a foto declarada") from erro
        cliente.set_standard_blob_tier(
            "Hot",
            rehydrate_priority="High" if velocidade == "expressa"
            else "Standard")

    def _aplicar_retencao_legal(self, chave, retencao_legal):
        # Azure: legal hold / política de imutabilidade no blob
        # (container precisa estar com versionamento/imutabilidade)
        from azure.storage.blob import ImmutabilityPolicy
        cliente = self.container.get_blob_client(chave)
        if retencao_legal.get("modo") == "legal_hold":
            cliente.set_legal_hold(True)
        else:
            cliente.set_immutability_policy(ImmutabilityPolicy(
                expiry_time=retencao_legal["ate"],
                policy_mode="Locked"
                if retencao_legal["modo"] == "conformidade"
                else "Unlocked"))

    def retencao_objeto(self, chave, versao=None):
        props = self._props(chave, versao)
        if props is None:
            return None
        politica = getattr(props, "immutability_policy", None)
        modo = None
        ate = None
        if politica is not None:
            ate = getattr(politica, "expiry_time", None)
            modo = ("COMPLIANCE"
                    if str(getattr(politica, "policy_mode", ""))
                    .lower() == "locked" else "GOVERNANCE")
        return {"legal_hold": bool(getattr(props, "has_legal_hold",
                                           False)),
                "modo": modo, "ate": ate}

    @staticmethod
    def _params_criptografia(criptografia):
        # Azure sempre criptografa em repouso com a chave da conta
        # (modo provedor); kms = encryption scope com a chave do cliente
        if criptografia and criptografia.get("modo") == "kms":
            return {"encryption_scope": criptografia["chave_id"]}
        return {}

    def criptografia_objeto(self, chave, versao=None):
        props = self._props(chave, versao)
        if props is None:
            return None
        escopo = getattr(props, "encryption_scope", None)
        if escopo:
            return {"modo": "kms", "chave_id": escopo}
        return {"modo": "provedor", "chave_id": None}

    def get(self, chave) -> bytes | None:
        return self.get_etag(chave)[0]

    def get_etag(self, chave):
        from azure.core.exceptions import ResourceNotFoundError
        try:
            download = self.container.download_blob(chave)
            return download.readall(), download.properties.etag
        except ResourceNotFoundError:
            return None, None

    def put_se_etag(self, chave, dados: bytes, etag, criptografia=None,
                    retencao_legal=None, arquivamento=None):
        from azure.core import MatchConditions
        from azure.core.exceptions import ResourceModifiedError
        condicao = ({"etag": etag,
                     "match_condition": MatchConditions.IfNotModified}
                    if etag else
                    {"match_condition": MatchConditions.IfMissing})
        try:
            self.container.upload_blob(
                chave, dados, overwrite=True, **condicao,
                **self._params_criptografia(criptografia),
                **self._params_arquivamento(arquivamento))
            if retencao_legal:
                self._aplicar_retencao_legal(chave, retencao_legal)
        except ResourceModifiedError as erro:
            raise _ConflitoManifesto(chave) from erro

    def tamanho(self, chave) -> int | None:
        from azure.core.exceptions import ResourceNotFoundError
        try:
            return self.container.get_blob_client(chave) \
                .get_blob_properties().size
        except ResourceNotFoundError:
            return None

    def listar(self, prefixo) -> list[str]:
        return [b.name for b in self.container.list_blobs(name_starts_with=prefixo)]

    def apagar(self, chave):
        self.container.delete_blob(chave)

    def versoes(self, chave) -> list[dict]:
        """Versões do blob (versionamento do Azure), atual primeiro."""
        saida = []
        for blob in self.container.list_blobs(
                name_starts_with=chave, include=["versions"]):
            if blob.name != chave:
                continue
            saida.append({
                "versao": getattr(blob, "version_id", None),
                "apagado": bool(getattr(blob, "deleted", False)),
                "atual": bool(getattr(blob, "is_current_version", False)),
                "tamanho": getattr(blob, "size", None)})
        saida.sort(key=lambda v: not v["atual"])
        return saida

    def get_versao(self, chave, versao) -> bytes | None:
        from azure.core.exceptions import ResourceNotFoundError
        try:
            return self.container.download_blob(
                chave, version_id=versao).readall()
        except ResourceNotFoundError:
            return None

    def tamanho_versao(self, chave, versao) -> int | None:
        props = self._props(chave, versao)
        return props.size if props is not None else None


def destino_do_projeto(destino: dict, nome: str) -> dict:
    """Subprefixo do projeto no espelho (manifesto próprio por projeto)."""
    prefixo = destino["prefixo"]
    return {**destino,
            "prefixo": f"{prefixo}/{nome}" if prefixo else nome,
            "endereco": destino["endereco"].rstrip("/") + f"/{nome}"}


def _cliente(destino):
    return _ClienteS3(destino) if destino["provedor"] == "s3" \
        else _ClienteAzure(destino)


def _conferir_graca_rotacao(manifesto, atestacao, contexto):
    """Graça/janela da rotação antes de RE-ASSINAR manifesto novo.

    Rodada 108: publicar conferia a graça (rodada 103), mas
    sincronizar bidirecional e replicar objetos re-assinavam o
    manifesto novo sem conferir — fora da graça, a sincronização
    trocava o manifesto antigo (inclusive sob legal hold) assinando
    com o par vencido, furando a trava. Manifesto retido continua
    verificável para leitura em qualquer idade; virar base de
    manifesto novo, não. Devolve aviso (dentro da graça/devida) ou
    None; fora da graça/janela levanta ErroNuvem sem copiar nada."""
    from motor_lake.assinatura import estado_rotacao, graca_ate
    estado = estado_rotacao(manifesto, atestacao)
    if estado == "rotacao_devida_fora_da_graca":
        limite = graca_ate(manifesto, atestacao)
        raise ErroNuvem(
            f"nuvem: rotação Ed25519 devida fora do prazo de graça "
            f"declarado em {contexto}"
            + (f" (graça até {limite.isoformat()})" if limite else "")
            + ": a época venceu, a graça passou e o par continua o "
            "mesmo — re-assinar o manifesto novo assim assinaria "
            "com par vencido para sempre, inclusive sobre manifesto "
            "antigo sob retenção legal. Gere um par novo "
            "(motor_lake.assinatura.gerar_par_chaves()), guarde no "
            ".env e declare a pública atual em "
            "chave_publica_env_anterior; o manifesto antigo "
            "continua verificável para leitura e nada foi copiado, "
            "trocado nem apagado")
    if estado == "anterior_fora_da_janela":
        raise ErroNuvem(
            f"nuvem: o manifesto de {contexto} foi assinado numa "
            "época de rotação anterior e a janela de sobreposição "
            "já venceu — ele continua verificável para leitura "
            "(inclusive sob retenção legal, com as públicas "
            "históricas declaradas), mas não vira base de manifesto "
            "novo re-assinado; nada foi copiado, trocado nem "
            "apagado")
    if estado in ("rotacao_devida", "rotacao_devida_na_graca"):
        aviso = (f"rotação Ed25519 devida em {contexto}: a época "
                 "venceu e o par continua o mesmo — gere um par "
                 "novo e declare a pública atual em "
                 "chave_publica_env_anterior")
        if estado == "rotacao_devida_na_graca":
            limite = graca_ate(manifesto, atestacao)
            aviso += (f"; prazo de graça até "
                      f"{limite.isoformat() if limite else '?'}: "
                      "passada essa data sem trocar o par, a "
                      "sincronização/publicação para")
        return aviso
    return None


def _com_retry(nome, acao, tentativas, espera_base, dormir):
    ultimo = None
    for tentativa in range(1, tentativas + 1):
        try:
            return acao()
        except (ErroNuvem, _ConflitoManifesto, _CondicionalNaoSuportado):
            raise
        except Exception as erro:  # noqa: BLE001 - transitório de rede
            codigo = str((getattr(erro, "response", {}) or {})
                         .get("Error", {}).get("Code", ""))
            mensagem_erro = str((getattr(erro, "response", {}) or {})
                                .get("Error", {}).get("Message", ""))
            if "ObjectLock" in mensagem_erro or \
                    "object lock" in mensagem_erro.lower() or \
                    "legal hold" in mensagem_erro.lower() or \
                    "immutab" in mensagem_erro.lower():
                raise ErroNuvem(
                    f"nuvem: {nome} recusado pela retenção legal "
                    f"({codigo}: {mensagem_erro}): Object Lock precisa "
                    "estar ligado na criação do bucket (S3) / política "
                    "de imutabilidade no container (Azure) — bucket "
                    "sem trava não aceita legal hold nem prazo; a "
                    "versão anterior continua apontada pelo manifesto"
                ) from erro
            if codigo in ("InvalidObjectState",
                          "RestoreAlreadyInProgress",
                          "InvalidStorageClass"):
                raise ErroNuvem(
                    f"nuvem: {nome} recusado pela classe de "
                    f"armazenamento ({codigo}): objeto em classe de "
                    "arquivo não lê nem troca sem restauração "
                    "pronta — restaure antes de ler/rollback; a "
                    "versão anterior continua apontada pelo "
                    "manifesto e nada foi apagado") from erro
            if codigo in ("AccessDenied", "KMSAccessDeniedException",
                          "UnauthorizedOperation", "InvalidClientTokenId") \
                    or "kms" in codigo.lower():
                raise ErroNuvem(
                    f"nuvem: {nome} sem permissão ({codigo}): confira se "
                    "a credencial do ambiente pode usar a chave KMS "
                    "declarada (kms:GenerateDataKey/kms:Encrypt para "
                    "subir, kms:Decrypt para baixar) e acessar o bucket; "
                    "a versão anterior continua apontada pelo manifesto"
                ) from erro
            ultimo = erro
            if tentativa < tentativas:
                dormir(espera_base * 2 ** (tentativa - 1))
    raise ErroNuvem(
        f"nuvem: {nome} falhou depois de {tentativas} tentativas "
        f"({type(ultimo).__name__}: {ultimo}); a versão anterior continua "
        "apontada pelo manifesto") from ultimo


def publicar_na_nuvem(pastas: dict, destino: dict, cliente=None,
                      tentativas: int = 3, espera_base: float = 0.5,
                      dormir=time.sleep, manter_versoes: int = 2,
                      criptografia=None, retencao_legal=None,
                      arquivamento=None, vacuum=None,
                      compaction=None,
                      assinatura=None,
                      manifesto_extra=None) -> dict:
    """Sobe as pastas publicadas como versão nova e troca o manifesto.

    ``pastas``: {rótulo: Path} — a chave é ``<prefixo>/versoes/<id>/
    <rótulo>/<relativo>``. Devolve {versao, arquivos, endereco, limpeza}.
    ``manter_versoes`` é a retenção declarada do espelho (padrão 2:
    vigente + anterior, o rollback); menos que 2 apagaria o rollback e
    é recusado. A limpeza devolvida é a auditoria do que foi apagado.
    ``criptografia`` é a declaração de ``nuvem.criptografia`` do projeto
    (SSE do provedor ou KMS com chave pelo ambiente): cada objeto sobe
    pedindo a criptografia e a conferência relê os metadados — provedor
    que ignorar o pedido não troca o manifesto. ``retencao_legal`` é a
    declaração de ``nuvem.retencao_legal`` (Object Lock/legal hold):
    cada objeto sobe travado e conferido, e a limpeza nunca apaga
    objeto sob retenção vigente — ele fica nomeado na auditoria.
    ``arquivamento`` é a classe de armazenamento declarada do espelho
    (``nuvem.arquivamento``): os arquivos da foto sobem nessa classe
    e são conferidos objeto a objeto, mas o manifesto fica sempre
    quente — manifesto arquivado seria ponteiro ilegível. Arquivar
    nunca apaga: expiração não existe nesta declaração.
    ``vacuum`` é a limpeza declarada de versões antigas
    (``retencao.vacuum``): a limpeza da publicação respeita a idade
    mínima e a simulação dele — versão além da retenção mas mais
    nova que a idade mínima fica, nomeada; em simulação nada é
    apagado e a auditoria lista o que apagaria. Vigente e rollback
    nunca são apagados. ``assinatura`` é a declaração de
    ``nuvem.assinatura`` (HMAC do manifesto, chave só no ambiente):
    o manifesto anterior é verificado antes de subir qualquer
    arquivo — adulterado ou sem assinatura (fora a adoção declarada)
    para a publicação sem trocar manifesto e sem apagar versão — e o
    manifesto novo sai assinado."""
    if not isinstance(manter_versoes, int) \
            or isinstance(manter_versoes, bool) or manter_versoes < 2:
        raise ErroNuvem(
            "nuvem: retenção do espelho precisa manter pelo menos 2 "
            "versões (a vigente e a anterior, que é o rollback); "
            f"veio {manter_versoes!r} — nada foi publicado nem apagado")
    cliente = cliente if cliente is not None else _cliente(destino)
    cripto = None
    if criptografia:
        from motor_lake.criptografia import (ErroCriptografia, resolver)
        try:
            cripto = resolver(criptografia, "espelho na nuvem")
        except ErroCriptografia as erro:
            raise ErroNuvem(str(erro)) from erro
        if not hasattr(cliente, "criptografia_objeto"):
            raise ErroNuvem(
                "nuvem: criptografia declarada, mas este cliente não "
                "sabe aplicá-la/conferi-la; nada foi publicado")
    trava = None
    if retencao_legal:
        from motor_lake.retencao_legal import (ErroRetencaoLegal,
                                               resolver)
        try:
            trava = resolver(retencao_legal, "espelho na nuvem")
        except ErroRetencaoLegal as erro:
            raise ErroNuvem(str(erro)) from erro
        if not hasattr(cliente, "retencao_objeto"):
            raise ErroNuvem(
                "nuvem: retenção legal declarada, mas este cliente "
                "não sabe aplicá-la/conferi-la; nada foi publicado")
    regra_compaction = None
    if compaction:
        from motor_lake.compaction import ErroCompaction
        from motor_lake.compaction import resolver_espelho as _res_comp
        try:
            regra_compaction = _res_comp(compaction,
                                         "espelho na nuvem")
        except ErroCompaction as erro:
            raise ErroNuvem(str(erro)) from erro
    regra_vacuum = None
    if vacuum:
        from motor_lake.vacuum import ErroVacuum
        from motor_lake.vacuum import resolver as _resolver_vacuum
        try:
            regra_vacuum = _resolver_vacuum(vacuum, "espelho na nuvem")
        except ErroVacuum as erro:
            raise ErroNuvem(str(erro)) from erro
        manter_versoes = max(manter_versoes,
                             regra_vacuum["manter_versoes"])
    frio = None
    if arquivamento:
        from motor_lake.arquivamento import (ErroArquivamento,
                                             resolver as _resolver_arq)
        try:
            frio = _resolver_arq(arquivamento, "espelho na nuvem")
        except ErroArquivamento as erro:
            raise ErroNuvem(str(erro)) from erro
        if not hasattr(cliente, "classe_objeto"):
            raise ErroNuvem(
                "nuvem: arquivamento declarado, mas este cliente "
                "não sabe aplicá-lo/conferi-lo; nada foi publicado")
    atestacao = None
    if assinatura:
        from motor_lake.assinatura import (ErroAssinatura,
                                           resolver as _resolver_ass)
        try:
            atestacao = _resolver_ass(assinatura, "espelho na nuvem")
        except ErroAssinatura as erro:
            raise ErroNuvem(str(erro)) from erro
    prefixo = destino["prefixo"]
    base = f"{prefixo}/" if prefixo else ""
    arquivos_locais = []
    for rotulo, pasta in pastas.items():
        pasta = Path(pasta)
        if not pasta.is_dir():
            continue
        for caminho in sorted(p for p in pasta.rglob("*") if p.is_file()):
            arquivos_locais.append(
                (f"{rotulo}/{caminho.relative_to(pasta).as_posix()}", caminho))
    if not arquivos_locais:
        raise ErroNuvem("nuvem: nada para espelhar (pastas publicadas vazias)")
    versao = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f") \
        + "-" + uuid.uuid4().hex[:8]
    manifesto_anterior, etag_anterior, ilegivel = _ler_manifesto_etag(
        destino, cliente)
    if manifesto_anterior and isinstance(
            manifesto_anterior.get("versao_formato"), int) and \
            manifesto_anterior["versao_formato"] > \
            VERSAO_FORMATO_MANIFESTO:
        # manifesto de versão mais nova da esteira: sobrescrever com o
        # formato daqui perderia campo que esta versão não conhece
        raise ErroNuvem(
            "nuvem: o manifesto do espelho é do formato "
            f"{manifesto_anterior['versao_formato']}, mais novo que o "
            f"que esta esteira conhece ({VERSAO_FORMATO_MANIFESTO}); "
            "atualize a esteira antes de publicar — nada foi publicado "
            "nem apagado e a versão vigente continua apontada")
    aviso_assinatura = None
    if atestacao and ilegivel:
        raise ErroNuvem(
            "nuvem: assinatura do manifesto declarada, mas o "
            "manifesto vigente está ilegível — não dá para atestar "
            "que ele não foi adulterado; nada foi publicado nem "
            "apagado (confira o bucket antes de republicar)")
    if atestacao and manifesto_anterior:
        # atestação: manifesto anterior adulterado (ponteiro trocado
        # na mão, hash editado) não vira base de rollback/limpeza —
        # para ANTES de subir arquivo ou apagar versão
        from motor_lake.assinatura import verificar as _verificar_ass
        estado_ass = _verificar_ass(manifesto_anterior, atestacao)
        if estado_ass == "invalida":
            raise ErroNuvem(
                "nuvem: a assinatura do manifesto vigente do espelho "
                "NÃO confere (manifesto adulterado ou chave trocada "
                "sem declarar a chave anterior da rotação; chave "
                f"declarada em {atestacao.get('chave_env') or atestacao.get('chave_privada_env')}) "
                "— nada foi publicado nem "
                "apagado e o manifesto continua como está; confira "
                "quem mexeu no bucket antes de republicar")
        if estado_ass == "valida":
            from motor_lake.assinatura import (
                estado_rotacao as _estado_rot)
            estado_rot = _estado_rot(manifesto_anterior, atestacao)
            if estado_rot == "rotacao_devida_fora_da_graca":
                from motor_lake.assinatura import graca_ate as _graca
                limite = _graca(manifesto_anterior, atestacao)
                raise ErroNuvem(
                    "nuvem: rotação Ed25519 devida fora do prazo "
                    "de graça declarado"
                    + (f" (graça até {limite.isoformat()})"
                       if limite else "")
                    + ": a época venceu, a graça passou e o par "
                    "continua o mesmo — publicar assim assinaria "
                    "com par vencido para sempre. Gere um par novo "
                    "(motor_lake.assinatura.gerar_par_chaves()), "
                    "guarde no .env e declare a pública atual em "
                    "chave_publica_env_anterior; o manifesto "
                    "antigo continua verificável para leitura. "
                    "Nada foi publicado nem apagado")
            if estado_rot in ("rotacao_devida",
                              "rotacao_devida_na_graca"):
                # Ed25519 assistida: época venceu com o mesmo par;
                # publica, mas nomeia a troca pendente (assistir,
                # não derivar par de chave-mestra)
                aviso_assinatura = (
                    "rotação Ed25519 devida: a época declarada "
                    "venceu e o par de chaves continua o mesmo — "
                    "gere um par novo "
                    "(motor_lake.assinatura.gerar_par_chaves()), "
                    "guarde no .env e declare a pública atual em "
                    "chave_publica_env_anterior para o manifesto "
                    "antigo continuar verificável na janela")
                if estado_rot == "rotacao_devida_na_graca":
                    from motor_lake.assinatura import (
                        graca_ate as _graca)
                    limite = _graca(manifesto_anterior, atestacao)
                    aviso_assinatura += (
                        f" Prazo de graça declarado até "
                        f"{limite.isoformat() if limite else '?'}: "
                        "passada essa data sem trocar o par, a "
                        "publicação para")
            if estado_rot == "anterior_fora_da_janela":
                raise ErroNuvem(
                    "nuvem: o manifesto vigente foi assinado numa "
                    "época de rotação anterior e a janela de "
                    "sobreposição declarada já venceu — ele "
                    "continua verificável para leitura, mas não "
                    "vira base de publicação nova (chave "
                    "aposentada não pode ser confiável para "
                    "sempre); nada foi publicado nem apagado. Se "
                    "a foto é legítima, aumente "
                    "janela_sobreposicao_dias de propósito na "
                    "configuração e rode de novo")
        if estado_ass == "ausente":
            if not atestacao["aceitar_anterior_sem_assinatura"]:
                raise ErroNuvem(
                    "nuvem: assinatura do manifesto declarada, mas o "
                    "manifesto vigente está SEM assinatura — nada foi "
                    "publicado nem apagado; se é a adoção da "
                    "assinatura num espelho que já existia, declare "
                    "aceitar_anterior_sem_assinatura: true uma vez "
                    "(a foto nova já sai assinada) e tire depois")
            aviso_assinatura = (
                "manifesto anterior sem assinatura aceito pela "
                "adoção declarada (aceitar_anterior_sem_assinatura); "
                "a foto nova sai assinada — tire a declaração")
    # compaction por região (rodada 122): manifesto que declara
    # compaction sem declaração desta publicação é regra afirmada
    # e nunca aplicada aqui (arquivo pequeno para sempre)
    if not regra_compaction and isinstance(
            (manifesto_anterior or {}).get("compaction"), dict):
        raise ErroNuvem(
            "nuvem: o manifesto vigente declara compaction "
            f"({manifesto_anterior['compaction']}), mas esta "
            "publicação não declarou nuvem.compaction — a regra "
            "seria afirmada sem nunca consolidar arquivo pequeno "
            "nesta região; declare nuvem.compaction com a regra "
            "desta região. Nada foi publicado nem apagado")
    entradas = {}
    dados_locais = {}
    for relativo, caminho in arquivos_locais:
        dados = caminho.read_bytes()
        dados_locais[relativo] = dados
        chave = f"{base}versoes/{versao}/{relativo}"
        _com_retry(f"envio de {relativo}",
                   lambda c=chave, d=dados: cliente.put(
                       c, d, **({"criptografia": cripto} if cripto
                                else {}),
                       **({"retencao_legal": trava} if trava
                          else {}),
                       **({"arquivamento": frio} if frio
                          else {})),
                   tentativas, espera_base, dormir)
        tamanho = _com_retry(f"conferência de {relativo}",
                             lambda c=chave: cliente.tamanho(c),
                             tentativas, espera_base, dormir)
        if tamanho != len(dados):
            raise ErroNuvem(
                f"nuvem: {relativo} chegou parcial ({tamanho} de "
                f"{len(dados)} bytes); manifesto NÃO foi trocado e a "
                "versão anterior continua valendo")
        if cripto:
            from motor_lake.criptografia import confere, descrever
            encontrada = _com_retry(
                f"conferência de criptografia de {relativo}",
                lambda c=chave: cliente.criptografia_objeto(c),
                tentativas, espera_base, dormir)
            if not confere(cripto, encontrada):
                raise ErroNuvem(
                    f"nuvem: {relativo} subiu com "
                    f"{descrever(encontrada)}, mas o declarado é "
                    f"{'KMS (chave do cliente)' if cripto['modo'] == 'kms' else 'SSE do provedor'}; "
                    "manifesto NÃO foi trocado e a versão anterior "
                    "continua valendo (confira a política de "
                    "criptografia do bucket)")
        if trava:
            from motor_lake.retencao_legal import confere as _confere_rl
            from motor_lake.retencao_legal import descrever as _desc_rl
            encontrada_rl = _com_retry(
                f"conferência de retenção legal de {relativo}",
                lambda c=chave: cliente.retencao_objeto(c),
                tentativas, espera_base, dormir)
            if not _confere_rl(trava, encontrada_rl):
                raise ErroNuvem(
                    f"nuvem: {relativo} subiu com "
                    f"{_desc_rl(encontrada_rl)}, mas o declarado é "
                    f"retenção legal {trava['modo']}; manifesto NÃO "
                    "foi trocado e a versão anterior continua valendo "
                    "(confira Object Lock/política de imutabilidade "
                    "do bucket)")
        if frio:
            from motor_lake.arquivamento import (confere as _confere_arq,
                                                 descrever as _desc_arq)
            encontrada_arq = _com_retry(
                f"conferência de classe de {relativo}",
                lambda c=chave: cliente.classe_objeto(c),
                tentativas, espera_base, dormir)
            if not _confere_arq(frio, encontrada_arq):
                raise ErroNuvem(
                    f"nuvem: {relativo} subiu com "
                    f"{_desc_arq(encontrada_arq)}, mas o declarado "
                    f"é classe {frio['classe']}; manifesto NÃO foi "
                    "trocado e a versão anterior continua valendo "
                    "(confira a regra de lifecycle do bucket)")
        entradas[relativo] = {"chave": chave, "tamanho": len(dados),
                              "sha256": hashlib.sha256(dados).hexdigest()}
    manifesto = {"versao_formato": VERSAO_FORMATO_MANIFESTO,
                 "versao": versao,
                 "gerado_em": datetime.now(timezone.utc).isoformat(),
                 "arquivos": entradas}
    if manifesto_anterior and manifesto_anterior.get("versao"):
        # rollback nomeado no ponteiro: time travel e auditoria
        # sabem qual foto estava vigente antes desta
        manifesto["anterior"] = manifesto_anterior["versao"]
    if cripto:
        # modo e nome da variável, nunca o id/credencial da chave
        manifesto["criptografia"] = {
            "modo": cripto["modo"], "chave_env": cripto["chave_env"]}
    if trava:
        from motor_lake.retencao_legal import registro as _registro_rl
        manifesto["retencao_legal"] = _registro_rl(trava)
    if frio:
        from motor_lake.arquivamento import registro as _registro_arq
        # manifesto sempre quente: ponteiro arquivado é ilegível
        manifesto["arquivamento"] = {
            **_registro_arq(frio), "manifesto_classe": "frequente"}
    if regra_compaction:
        # só a regra DESTA região, aplicada após publicar
        manifesto["compaction"] = dict(regra_compaction)
    if manifesto_extra:
        # ex.: replicação nomeando a versão de origem; nunca segredo
        manifesto.update(manifesto_extra)
    if atestacao:
        # assina por último: a assinatura cobre versão, arquivos/
        # hashes, anterior e os registros declarados acima
        from motor_lake.assinatura import assinar as _assinar
        manifesto = _assinar(manifesto, atestacao)
    corpo = json.dumps(manifesto, ensure_ascii=False,
                       indent=1).encode("utf-8")
    chave_manifesto = f"{base}_manifesto.json"
    # ponteiro por último e condicional: antes disto quem lê vê a versão
    # anterior inteira; se outra publicação trocou o manifesto enquanto
    # esta subia, esta não sobrescreve a vencedora (conteúdo dela pode
    # ser mais novo) — para nomeando o conflito, sem limpeza nenhuma
    try:
        if hasattr(cliente, "put_se_etag"):
            try:
                _com_retry("troca do manifesto",
                           lambda: cliente.put_se_etag(
                               chave_manifesto, corpo, etag_anterior,
                               **({"criptografia": cripto} if cripto
                                  else {}),
                               **({"retencao_legal": trava} if trava
                                  else {})),
                           tentativas, espera_base, dormir)
            except _CondicionalNaoSuportado:
                _trocar_conferindo(cliente, destino, chave_manifesto,
                                   corpo, manifesto_anterior, tentativas,
                                   espera_base, dormir, cripto, trava)
        else:
            _trocar_conferindo(cliente, destino, chave_manifesto, corpo,
                               manifesto_anterior, tentativas,
                               espera_base, dormir, cripto, trava)
    except _ConflitoManifesto as erro:
        raise ErroNuvem(
            "nuvem: outra publicação trocou o manifesto enquanto esta "
            "subia os arquivos; a versão vencedora continua apontada e "
            "intacta e esta NÃO sobrescreveu nada — rode de novo para "
            "publicar o conteúdo local atual") from erro
    # limpeza/retenção declarada: mantém ``manter_versoes`` versões
    # (vigente + anterior/rollback + as mais novas seguintes) e só
    # apaga versão MAIS ANTIGA que a anterior mantida — versão mais
    # nova pode ser de publicação simultânea que ainda vai trocar o
    # manifesto, e apagá-la deixaria o manifesto dela apontando para
    # arquivo inexistente. Manifesto anterior ilegível: não apaga nada
    # (a anterior é o rollback de quem lê, mesmo sem manifesto legível
    # apontando). O que foi apagado volta em ``limpeza`` (auditoria).
    manter = {versao}
    anterior = (manifesto_anterior or {}).get("versao")
    if anterior:
        manter.add(anterior)
    teto_limpeza = anterior or versao
    limpeza = {"manter_versoes": manter_versoes,
               "versoes_mantidas": sorted(manter),
               "versoes_apagadas": [], "arquivos_apagados": 0}
    if not ilegivel:
        try:
            chaves = cliente.listar(f"{base}versoes/")
            donos = {}
            for chave in chaves:
                dono = chave[len(base) + len("versoes/"):].split("/", 1)[0]
                donos.setdefault(dono, []).append(chave)
            candidatas = sorted(
                (d for d in donos if d not in manter and d < teto_limpeza),
                reverse=True)
            # vagas além de vigente+rollback ficam com as mais novas
            vagas = max(0, manter_versoes - len(manter))
            manter.update(candidatas[:vagas])
            if regra_vacuum:
                limpeza["vacuum"] = {
                    "idade_minima_dias":
                        regra_vacuum["idade_minima_dias"],
                    "simulacao": regra_vacuum["simulacao"]}
            for dono in candidatas[vagas:]:
                if regra_vacuum:
                    from motor_lake.vacuum import idade_versao_dias
                    idade = idade_versao_dias(dono)
                    if idade is None or idade < \
                            regra_vacuum["idade_minima_dias"]:
                        # vacuum declarado: versão jovem demais (ou
                        # sem idade reconhecível) fica, nomeada —
                        # limpar na publicação sem idade mínima era
                        # apagar foto antiga sem prazo de volta
                        limpeza.setdefault(
                            "versoes_mantidas_idade_minima",
                            []).append(dono)
                        limpeza["versoes_mantidas"].append(dono)
                        continue
                    if regra_vacuum["simulacao"]:
                        limpeza.setdefault(
                            "versoes_que_apagaria", []).append(dono)
                        limpeza["arquivos_que_apagaria"] = \
                            limpeza.get("arquivos_que_apagaria", 0) \
                            + len(donos[dono])
                        continue
                retidos = []
                from motor_lake.vacuum import chaves_referenciadas
                referenciadas = chaves_referenciadas(
                    manifesto_anterior)
                for chave in donos[dono]:
                    # chave referenciada pelo manifesto anterior
                    # (rollback sincronizado aponta para versão
                    # antiga) nunca é apagada pela limpeza
                    if chave in referenciadas:
                        limpeza.setdefault(
                            "mantidos_referenciados",
                            []).append(chave)
                        retidos.append(chave)
                        continue
                    # retenção legal vigente nunca é apagada pela
                    # limpeza, mesmo fora da retenção de versões:
                    # fica, nomeada na auditoria
                    if hasattr(cliente, "retencao_objeto"):
                        from motor_lake.retencao_legal import vigente
                        if vigente(cliente.retencao_objeto(chave)):
                            retidos.append(chave)
                            continue
                    cliente.apagar(chave)
                    limpeza["arquivos_apagados"] += 1
                if retidos:
                    legais = [c for c in retidos
                              if c not in limpeza.get(
                                  "mantidos_referenciados", [])]
                    if legais:
                        limpeza.setdefault(
                            "retidos_legalmente", []).extend(legais)
                    limpeza["versoes_mantidas"].append(dono)
                else:
                    limpeza["versoes_apagadas"].append(dono)
            limpeza["versoes_mantidas"] = sorted(
                set(limpeza["versoes_mantidas"]) | manter)
            limpeza["versoes_apagadas"].sort()
        except Exception:  # noqa: BLE001 - limpeza é enfeite, não desfaz
            limpeza["aviso"] = "limpeza do espelho falhou; nenhuma " \
                               "versão foi apagada nesta rodada"
    resultado = {"versao": versao, "arquivos": len(entradas),
                 "endereco": destino["endereco"], "limpeza": limpeza}
    if regra_compaction:
        # consolida os pequenos DESTA região depois de publicar;
        # original nunca é apagado (compaction não é vacuum) e
        # falha aqui não desfaz a publicação, sai nomeada
        from motor_lake.compaction import aplicar_espelho
        try:
            resultado["compaction"] = aplicar_espelho(
                destino, cliente, dados_locais, regra_compaction,
                criptografia=cripto, arquivamento=frio,
                retencao_legal=trava)
        except Exception as erro:  # noqa: BLE001 - parcial nomeada
            resultado["compaction"] = {
                "aviso": (f"compaction desta região falhou "
                          f"({erro}); a foto nova está vigente e "
                          "nenhum arquivo foi apagado")}
    if cripto:
        resultado["criptografia"] = {
            "modo": cripto["modo"], "chave_env": cripto["chave_env"]}
    if trava:
        from motor_lake.retencao_legal import registro as _registro_rl2
        resultado["retencao_legal"] = _registro_rl2(trava)
    if frio:
        from motor_lake.arquivamento import (precisa_restauracao,
                                             registro as _registro_arq2)
        resultado["arquivamento"] = {
            **_registro_arq2(frio), "manifesto_classe": "frequente"}
        if precisa_restauracao(frio["classe"]):
            resultado["arquivamento"]["aviso"] = (
                "a foto subiu em classe de arquivo: para ler ou "
                "fazer rollback é preciso restaurar os objetos "
                "antes (o manifesto continua quente e legível); "
                "arquivar não apagou nada")
    if atestacao:
        from motor_lake.assinatura import registro as _registro_ass
        resultado["assinatura"] = _registro_ass(atestacao)
        if aviso_assinatura:
            resultado["assinatura"]["aviso"] = aviso_assinatura
    if ilegivel:
        resultado["aviso"] = ("manifesto anterior estava ilegível; "
                              "nenhuma versão antiga foi apagada")
    return resultado


def _trocar_conferindo(cliente, destino, chave_manifesto, corpo,
                       manifesto_anterior, tentativas, espera_base,
                       dormir, cripto=None, trava=None):
    """Sem escrita condicional no provedor: relê e compara antes de
    trocar (janela de corrida menor, não zero — nomeado no módulo)."""
    atual, _etag, _ilegivel = _ler_manifesto_etag(destino, cliente)
    versao_atual = (atual or {}).get("versao")
    versao_esperada = (manifesto_anterior or {}).get("versao")
    if versao_atual != versao_esperada:
        raise _ConflitoManifesto(chave_manifesto)
    _com_retry("troca do manifesto",
               lambda: cliente.put(
                   chave_manifesto, corpo,
                   **({"criptografia": cripto} if cripto else {}),
                   **({"retencao_legal": trava} if trava else {})),
               tentativas, espera_base, dormir)


def _normalizar_manifesto(manifesto, destino) -> dict | None:
    """Manifesto de formato antigo -> formato atual, só em memória.

    Antigo: sem ``versao_formato``, ponteiro em ``atual``/
    ``versao_atual``, ``arquivos`` em lista de relativos ou mapa
    relativo->chave. Sem isto o manifesto antigo era 'ilegível': a
    limpeza nunca rodava e, na publicação seguinte já no formato novo,
    a versão antiga (rollback de quem lia) era apagada como órfã."""
    if not isinstance(manifesto, dict):
        return None
    versao = manifesto.get("versao") or manifesto.get("atual") \
        or manifesto.get("versao_atual")
    if not versao:
        return None
    prefixo = destino["prefixo"]
    base = f"{prefixo}/" if prefixo else ""
    arquivos_brutos = manifesto.get("arquivos") or {}
    arquivos = {}
    if isinstance(arquivos_brutos, list):
        for relativo in arquivos_brutos:
            arquivos[str(relativo)] = {
                "chave": f"{base}versoes/{versao}/{relativo}"}
    elif isinstance(arquivos_brutos, dict):
        for relativo, entrada in arquivos_brutos.items():
            arquivos[str(relativo)] = entrada if isinstance(entrada, dict) \
                else {"chave": str(entrada)}
    return {**manifesto,
            "versao_formato": manifesto.get("versao_formato", 0),
            "versao": versao,
            "gerado_em": manifesto.get("gerado_em")
            or manifesto.get("criado_em"),
            "arquivos": arquivos}


def _ler_manifesto_etag(destino, cliente):
    """(manifesto|None, etag|None, ilegivel) — ilegível ≠ ausente.

    Manifesto antigo arquivado (rodada 113): lifecycle do bucket
    pode mover o ``_manifesto.json`` para arquivo/arquivo_profundo
    mesmo ele nascendo quente — ler derrubava publicar/sincronizar/
    restaurar com ``InvalidObjectState`` cru do provedor, sem pedir
    restauração e sem nunca chegar à conferência de assinatura/
    graça. Agora a restauração é pedida e a leitura para nomeando
    classe e restauração; manifesto arquivado não é manifesto
    ilegível nem ausente (tratar como ausente republicaria por
    cima da história)."""
    prefixo = destino["prefixo"]
    chave = f"{prefixo + '/' if prefixo else ''}_manifesto.json"
    if hasattr(cliente, "classe_objeto"):
        encontrada = cliente.classe_objeto(chave)
        if encontrada:
            from motor_lake.arquivamento import precisa_restauracao
            if precisa_restauracao(encontrada.get("classe")) \
                    and not encontrada.get("restaurado_ate"):
                pedida = bool(encontrada.get(
                    "restauracao_em_andamento"))
                if not pedida and hasattr(cliente, "restaurar"):
                    try:
                        cliente.restaurar(chave, dias=7,
                                          velocidade="padrao")
                        pedida = True
                    except Exception as erro:  # noqa: BLE001
                        raise ErroNuvem(
                            "nuvem: o manifesto do espelho está "
                            "arquivado (classe "
                            f"{encontrada.get('classe')}) e não "
                            "consegui pedir a restauração dele "
                            f"({erro}); nada foi publicado, "
                            "copiado nem apagado") from erro
                raise ErroNuvem(
                    "nuvem: o manifesto do espelho está arquivado "
                    f"(classe {encontrada.get('classe')}) e ainda "
                    "não foi restaurado — "
                    + ("restauração já em andamento" if pedida
                       else "restauração pedida agora")
                    + "; sem ler o manifesto antigo não dá para "
                    "conferir assinatura/graça de rotação nem "
                    "trocar o ponteiro com segurança, então nada "
                    "foi publicado, copiado, restaurado nem "
                    "apagado — rode de novo depois que a "
                    "restauração ficar pronta (e confira a regra "
                    "de lifecycle: manifesto precisa ficar quente)")
    if hasattr(cliente, "get_etag"):
        bruto, etag = cliente.get_etag(chave)
    else:
        bruto, etag = cliente.get(chave), None
    if not bruto:
        return None, etag, False
    try:
        manifesto = json.loads(bruto.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, etag, True
    normalizado = _normalizar_manifesto(manifesto, destino)
    if normalizado is None:
        return None, etag, True
    return normalizado, etag, False


def replicacao_declarada(projeto) -> dict | None:
    """Declaração ``nuvem.replicacao`` do projeto (ou None)."""
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    replicacao = nuvem.get("replicacao")
    return replicacao if isinstance(replicacao, dict) else None


def destino_replica(projeto, nome_projeto) -> dict | None:
    """Destino secundário declarado -> destino no subprefixo do projeto.

    O endereço mora na variável de ambiente declarada em
    ``destino_env`` (padrão ``DATALAKE_NUVEM_REPLICA``); variável
    ausente devolve None (o chamador avisa nomeando a variável —
    declarado sem endereço não finge réplica)."""
    replicacao = replicacao_declarada(projeto)
    if not replicacao:
        return None
    variavel = str(replicacao.get("destino_env")
                   or "DATALAKE_NUVEM_REPLICA")
    valor = _env(variavel)
    if not valor:
        return None
    return destino_do_projeto(destino_nuvem(valor), nome_projeto)


def _mesmo_destino(a, b) -> bool:
    return (a.get("provedor") == b.get("provedor")
            and a.get("recipiente") == b.get("recipiente")
            and a.get("prefixo") == b.get("prefixo")
            and a.get("conta") == b.get("conta"))


def publicar_com_replica(pastas: dict, destino: dict,
                         destino_secundario: dict | None,
                         cliente=None, cliente_replica=None,
                         **opcoes) -> dict:
    """Publica no primário e replica a mesma foto no secundário.

    Réplica igual ao primário reprova ANTES de publicar qualquer
    coisa (replicar para si mesmo apagaria o rollback na limpeza).
    Falha na réplica é parcial e nomeada no resultado
    (``replicacao.estado == "falhou"``): o primário já publicado
    continua vigente, o manifesto anterior da réplica continua
    apontando a foto anterior inteira e NADA da origem é apagado
    para compensar. Criptografia/retenção legal declaradas valem
    nos dois destinos."""
    if destino_secundario is not None and _mesmo_destino(
            destino, destino_secundario):
        raise ErroNuvem(
            "nuvem: o destino da replicação é o mesmo do espelho "
            f"primário ({destino.get('endereco')}); réplica precisa "
            "ser outro bucket/container ou prefixo — nada foi "
            "publicado nem apagado")
    resultado = publicar_na_nuvem(pastas, destino, cliente=cliente,
                                  **opcoes)
    if destino_secundario is None:
        return resultado
    try:
        replica = publicar_na_nuvem(
            pastas, destino_secundario, cliente=cliente_replica,
            manifesto_extra={"replicacao": {
                "origem": destino.get("endereco"),
                "versao_origem": resultado["versao"]}},
            **opcoes)
        resultado["replicacao"] = {
            "estado": "replicada",
            "endereco": destino_secundario.get("endereco"),
            "versao": replica["versao"],
            "versao_origem": resultado["versao"],
            "arquivos": replica["arquivos"],
            "limpeza": replica.get("limpeza")}
    except Exception as erro:  # noqa: BLE001 - falha parcial nomeada
        resultado["replicacao"] = {
            "estado": "falhou",
            "endereco": destino_secundario.get("endereco"),
            "versao_origem": resultado["versao"],
            "erro": str(erro),
            "aviso": ("a foto nova está vigente no espelho "
                      "primário e a réplica continua na foto "
                      "anterior inteira (manifesto dela não foi "
                      "trocado); nada da origem foi apagado — "
                      "rode de novo para replicar a foto atual")}
    return resultado


def replicacao_objetos_declarada(projeto) -> dict | None:
    """Declaração ``nuvem.replicacao_objetos`` do projeto (ou None)."""
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("replicacao_objetos")
    return cfg if isinstance(cfg, dict) and cfg else None


def destino_replicacao_objetos(projeto, nome_projeto) -> dict | None:
    """Destino da replicação de objetos (endereço só no ambiente)."""
    cfg = replicacao_objetos_declarada(projeto)
    if not cfg:
        return None
    variavel = str(cfg.get("destino_env")
                   or "DATALAKE_NUVEM_OBJETOS")
    valor = _env(variavel)
    if not valor:
        return None
    return destino_do_projeto(destino_nuvem(valor), nome_projeto)


def _trava_da_origem(encontrada):
    """Retenção lida no objeto de origem -> trava para aplicar na cópia.

    Preservar é nunca enfraquecer: legal hold continua legal hold,
    conformidade continua conformidade até a mesma data."""
    if not encontrada:
        return None
    from motor_lake.retencao_legal import vigente
    if not vigente(encontrada):
        return None
    if encontrada.get("legal_hold"):
        return {"modo": "legal_hold", "ate": None, "dias": None}
    modo = {"GOVERNANCE": "governanca",
            "COMPLIANCE": "conformidade"}.get(
                str(encontrada.get("modo") or "").upper())
    if modo and encontrada.get("ate"):
        return {"modo": modo, "ate": encontrada["ate"], "dias": None}
    return None


def _trava_mais_forte(*travas):
    """A trava que nunca enfraquece nenhuma das outras (rodada 102).

    legal_hold (sem prazo) > conformidade > governança; mesmo modo,
    o prazo mais longo. None quando nenhuma trava está vigente."""
    candidatas = [t for t in travas if t]
    if not candidatas:
        return None
    forca = {"legal_hold": 3, "conformidade": 2, "governanca": 1}
    return max(candidatas, key=lambda t: (
        forca.get(t.get("modo"), 0),
        t["ate"].timestamp() if t.get("ate") else 0))


def replicar_objetos(origem: dict, destino: dict,
                     cliente_origem=None, cliente_destino=None,
                     preservar_retencao_legal: bool = True,
                     assinatura=None, retencao_legal=None) -> dict:
    """Copia os objetos da foto vigente de um bucket para outro.

    Diferente de ``replicacao`` (republica do disco local), aqui a
    cópia é objeto a objeto a partir do manifesto da origem: hash de
    cada objeto confere antes de copiar, a retenção legal da origem
    é preservada na cópia (legal hold/conformidade nunca viram cópia
    sem trava em silêncio) e o manifesto do destino só troca no fim,
    com as chaves reescritas. Falha parcial nomeia o que copiou e o
    que faltou, sem trocar o manifesto do destino e sem tocar na
    origem. Manifesto de origem assinado exige a assinatura declarada
    na cópia (re-assina o manifesto novo); sem declarar, reprova em
    vez de copiar assinatura que não confere nas chaves novas."""
    if _mesmo_destino(origem, destino):
        raise ErroNuvem(
            "nuvem: o destino da replicação de objetos é o mesmo da "
            f"origem ({origem.get('endereco')}); cópia precisa ser "
            "outro bucket/container ou prefixo — nada foi copiado")
    cliente_o = cliente_origem if cliente_origem is not None \
        else _cliente(origem)
    cliente_d = cliente_destino if cliente_destino is not None \
        else _cliente(destino)
    manifesto, _etag_o, ilegivel = _ler_manifesto_etag(origem, cliente_o)
    if ilegivel or not manifesto:
        raise ErroNuvem(
            "nuvem: replicação de objetos sem manifesto legível na "
            f"origem ({origem.get('endereco')}); nada foi copiado — "
            "publique a foto no espelho primário antes de replicar")
    atestacao = None
    if assinatura:
        from motor_lake.assinatura import (ErroAssinatura, resolver,
                                           verificar)
        try:
            atestacao = resolver(assinatura, "replicação de objetos")
        except ErroAssinatura as erro:
            raise ErroNuvem(str(erro)) from erro
        if verificar(manifesto, atestacao) != "valida":
            raise ErroNuvem(
                "nuvem: a assinatura do manifesto de origem NÃO "
                "confere (adulterado ou chave trocada sem declarar "
                "a anterior); nada foi copiado nem apagado")
        aviso_graca = _conferir_graca_rotacao(
            manifesto, atestacao, "origem da replicação de objetos")
    elif isinstance(manifesto.get("assinatura"), dict):
        raise ErroNuvem(
            "nuvem: o manifesto de origem tem assinatura, mas a "
            "replicação de objetos não declarou nuvem.assinatura — "
            "copiar a assinatura para chaves novas a invalidaria em "
            "silêncio; declare a assinatura para re-assinar o "
            "manifesto do destino. Nada foi copiado")
    trava_declarada = None
    if retencao_legal:
        from motor_lake.retencao_legal import (ErroRetencaoLegal,
                                               resolver)
        try:
            trava_declarada = resolver(retencao_legal,
                                       "replicação de objetos")
        except ErroRetencaoLegal as erro:
            raise ErroNuvem(str(erro)) from erro
    versao = manifesto["versao"]
    prefixo_destino = destino["prefixo"]
    base_destino = f"{prefixo_destino}/" if prefixo_destino else ""
    # pré-conferência inteira antes de copiar qualquer objeto:
    # existência, hash e retenção da origem (ordem barata->cara não
    # muda estado; copiar metade para descobrir o resto é o defeito)
    plano = []
    for relativo, entrada in sorted(
            (manifesto.get("arquivos") or {}).items()):
        chave_origem = (entrada or {}).get("chave")
        dados = cliente_o.get(chave_origem) if chave_origem else None
        if dados is None:
            raise ErroNuvem(
                f"nuvem: objeto '{relativo}' do manifesto de origem "
                "não existe no bucket; nada foi copiado e o "
                "manifesto do destino não foi trocado")
        if (entrada or {}).get("sha256") and hashlib.sha256(
                dados).hexdigest() != entrada["sha256"]:
            raise ErroNuvem(
                f"nuvem: objeto '{relativo}' da origem não confere "
                "com o hash do manifesto (adulterado ou parcial); "
                "nada foi copiado")
        trava = trava_declarada
        if preservar_retencao_legal and hasattr(
                cliente_o, "retencao_objeto"):
            trava_origem = _trava_da_origem(
                cliente_o.retencao_objeto(chave_origem))
            if trava_origem:
                trava = _trava_mais_forte(trava, trava_origem)
        if trava and not hasattr(cliente_d, "retencao_objeto"):
            raise ErroNuvem(
                "nuvem: objeto sob retenção legal na origem, mas o "
                "cliente do destino não sabe aplicar/conferir a "
                "trava; nada foi copiado (cópia sem trava seria "
                "downgrade silencioso da retenção)")
        plano.append((relativo, entrada, dados, trava))
    if not plano:
        raise ErroNuvem(
            "nuvem: manifesto de origem sem arquivos; nada foi "
            "copiado")
    manifesto_anterior_d, etag_d, _ilegivel_d = _ler_manifesto_etag(
        destino, cliente_d)
    entradas = {}
    copiados = []
    try:
        for relativo, entrada, dados, trava in plano:
            chave_destino = (f"{base_destino}versoes/{versao}/"
                             f"{relativo}")
            cliente_d.put(
                chave_destino, dados,
                **({"retencao_legal": trava} if trava else {}))
            if cliente_d.tamanho(chave_destino) != len(dados):
                raise ErroNuvem(
                    f"objeto '{relativo}' chegou parcial no destino")
            if trava:
                from motor_lake.retencao_legal import confere
                if not confere(trava, cliente_d.retencao_objeto(
                        chave_destino)):
                    raise ErroNuvem(
                        f"objeto '{relativo}' copiado sem a retenção "
                        "legal da origem (confira Object Lock/"
                        "política de imutabilidade do bucket de "
                        "destino)")
            entradas[relativo] = {
                "chave": chave_destino, "tamanho": len(dados),
                "sha256": hashlib.sha256(dados).hexdigest()}
            copiados.append(relativo)
    except Exception as erro:  # noqa: BLE001 - parcial nomeada
        faltantes = [r for r, *_ in plano if r not in copiados]
        raise ErroNuvem(
            "nuvem: replicação de objetos parcial — copiados: "
            f"{', '.join(copiados) or 'nenhum'}; faltantes: "
            f"{', '.join(faltantes)}; causa: {erro}. O manifesto do "
            "destino NÃO foi trocado (a foto anterior dele continua "
            "valendo) e a origem ficou intacta; rode de novo para "
            "completar a cópia") from erro
    # compaction/vacuum são regra DESTA região (rodadas 117/122):
    # o manifesto do destino não herda a regra da origem
    # afirmando limpeza/consolidação que ninguém aplica lá
    novo = {k: v for k, v in manifesto.items()
            if k not in ("assinatura", "arquivos", "anterior",
                         "compaction", "vacuum")}
    novo["arquivos"] = entradas
    if manifesto_anterior_d and manifesto_anterior_d.get("versao"):
        novo["anterior"] = manifesto_anterior_d["versao"]
    novo["replicacao_objetos"] = {
        "origem": origem.get("endereco"),
        "versao_origem": versao,
        "objetos": len(entradas),
        "retencao_preservada": bool(preservar_retencao_legal)}
    if atestacao:
        from motor_lake.assinatura import assinar
        novo = assinar(novo, atestacao)
    corpo = json.dumps(novo, ensure_ascii=False, indent=1).encode(
        "utf-8")
    chave_manifesto = f"{base_destino}_manifesto.json"
    # manifesto por último e condicional, como na publicação
    try:
        if hasattr(cliente_d, "put_se_etag"):
            try:
                cliente_d.put_se_etag(chave_manifesto, corpo, etag_d)
            except _CondicionalNaoSuportado:
                _trocar_conferindo(cliente_d, destino, chave_manifesto,
                                   corpo, manifesto_anterior_d, 1, 0,
                                   lambda _s: None)
        else:
            _trocar_conferindo(cliente_d, destino, chave_manifesto,
                               corpo, manifesto_anterior_d, 1, 0,
                               lambda _s: None)
    except _ConflitoManifesto as erro:
        raise ErroNuvem(
            "nuvem: outra publicação trocou o manifesto do destino "
            "enquanto os objetos copiavam; a versão vencedora "
            "continua apontada e esta cópia não sobrescreveu nada — "
            "rode de novo") from erro
    return {"estado": "replicada", "objetos": len(entradas),
            "versao": versao, "versao_origem": versao,
            "origem": origem.get("endereco"),
            "endereco": destino.get("endereco"),
            "retencao_preservada": bool(preservar_retencao_legal),
            **({"aviso": aviso_graca}
               if assinatura and aviso_graca else {})}


RESOLUCOES_BIDIRECIONAL = ("manual", "mais_recente", "primario_vence",
                           "secundario_vence")


def replicacao_bidirecional_declarada(projeto) -> dict | None:
    """Declaração ``nuvem.replicacao_bidirecional`` do projeto (ou None)."""
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("replicacao_bidirecional")
    return cfg if isinstance(cfg, dict) and cfg else None


def destino_replicacao_bidirecional(projeto, nome_projeto) -> dict | None:
    """Outro lado da sincronização (endereço só no ambiente)."""
    cfg = replicacao_bidirecional_declarada(projeto)
    if not cfg:
        return None
    variavel = str(cfg.get("destino_env") or "DATALAKE_NUVEM_BIDIRECIONAL")
    valor = _env(variavel)
    if not valor:
        return None
    return destino_do_projeto(destino_nuvem(valor), nome_projeto)


def sincronizar_bidirecional(primario: dict, secundario: dict,
                             resolucao: str = "manual",
                             cliente_primario=None,
                             cliente_secundario=None,
                             assinatura=None,
                             retencao_legal=None,
                             preservar_retencao_legal: bool = True,
                             criptografia_primario=None,
                             criptografia_secundario=None,
                             arquivamento_primario=None,
                             arquivamento_secundario=None,
                             vacuum_primario=None,
                             vacuum_secundario=None,
                             compaction_primario=None,
                             compaction_secundario=None,
                             assinatura_primario=None,
                             assinatura_secundario=None,
                             rotulo_primario: str = "primario",
                             rotulo_secundario: str = "secundario") -> dict:
    """Sincroniza os dois espelhos nos dois sentidos, sem perder dado.

    Antes, ``nuvem.replicacao_bidirecional`` era campo desconhecido:
    dois buckets escritos por lados diferentes divergiam em silêncio e
    a cópia manual de um lado apagava a versão do outro. Agora os dois
    manifestos são comparados arquivo a arquivo (hash): arquivo só de
    um lado copia para o outro; mesmo hash não copia; hash diferente
    no mesmo arquivo é **conflito** e a resolução é a declarada —
    ``manual`` não sobrescreve nenhum dos dois (sincroniza o resto e
    nomeia o conflito), ``mais_recente``/``primario_vence``/
    ``secundario_vence`` escolhem o vencedor declarado e a cópia
    perdedora é preservada em ``conflitos/`` nos dois lados, nomeada
    no manifesto novo. Nada é apagado em nenhum caminho; manifesto
    assinado exige a assinatura declarada, confere nos dois lados e
    re-assina os dois manifestos novos.

    Retenção legal (rodada 102): objeto sob legal hold/conformidade
    num lado chegava ao outro SEM a trava (cópia apagável do dado
    retido) e o perdedor preservado também. Agora a trava vigente de
    qualquer lado — ou a declarada em ``nuvem.retencao_legal`` — é
    aplicada e conferida em toda cópia (inclusive recópia de objeto
    já convergido sem trava) e no perdedor, pela trava mais forte;
    cliente que não sabe aplicar reprova antes de copiar. Nada
    retido é apagado: sincronizar nunca apaga, e a trava viaja.

    KMS por região (rodada 107): antes, sincronizar copiava sem
    criptografia nenhuma — objeto KMS no primário chegava à outra
    região com o padrão do bucket e o manifesto novo herdava o
    campo ``criptografia`` antigo afirmando KMS. Agora cada lado
    declara a sua (``criptografia_primario``/
    ``criptografia_secundario``): cópia, perdedor e manifesto sobem
    com a chave DA REGIÃO DE DESTINO, conferidos objeto a objeto;
    convergido com a chave errada é recopiado; manifesto que
    declara criptografia sem declaração do lado reprova antes de
    copiar; falta de permissão nomeia lado e variável, sem trocar
    manifesto.

    Arquivamento frio por região (rodada 112): antes, sincronizar
    copiava sem classe nenhuma — objeto frio no primário chegava à
    outra região quente (pagando quente, ou fora da regra de
    lifecycle declarada), o perdedor idem, o manifesto novo herdava
    o campo ``arquivamento`` antigo afirmando a classe, e objeto em
    arquivo/arquivo_profundo derrubava a pré-conferência com erro
    cru do provedor. Agora cada lado declara a sua classe
    (``arquivamento_primario``/``arquivamento_secundario``): cópia
    e perdedor sobem na classe DA REGIÃO DE DESTINO, conferidos
    objeto a objeto; convergido na classe errada é recopiado;
    manifesto que declara arquivamento sem declaração do lado
    reprova antes de copiar; o manifesto novo registra só a classe
    do próprio lado e ele mesmo fica quente (ponteiro legível).
    Objeto arquivado sem restauração pronta: a restauração é
    pedida com dias/velocidade declarados e a sincronização para
    nomeando objeto, lado e classe — nada copiado nem apagado;
    rode de novo depois que restaurar.

    Compaction por região (rodada 122): antes, sincronizar nunca
    consolidava os arquivos pequenos do espelho e o manifesto novo
    herdava o campo ``compaction`` antigo afirmando regra que
    ninguém aplicava naquela região. Agora cada lado declara a sua
    (``compaction_primario``/``compaction_secundario``): depois de
    convergir, cada região consolida os próprios arquivos pequenos
    num objeto determinístico em ``compactado/`` com a
    chave/classe/trava da região, conferido por hash; original
    nunca é apagado (compaction não é vacuum), conflito manual não
    compacta nada, manifesto que declara compaction sem
    declaração do lado reprova antes de copiar e o manifesto novo
    registra só a regra do próprio lado.

    Assinatura por região (rodada 127): antes, uma assinatura só
    valia para os dois lados — região com par de chaves próprio
    não verificava (a chave do primário não confere o manifesto
    dela) e, se conferisse, o manifesto dela seria re-assinado
    com a chave privada do primário. Agora cada lado declara a
    sua (``assinatura_primario``/``assinatura_secundario``;
    ``assinatura`` continua valendo para os dois quando não há
    declaração por lado): cada manifesto é verificado e
    re-assinado com a chave DA REGIÃO DELE, graça conferida por
    lado, manifesto assinado sem declaração do lado reprova
    antes de copiar e chave privada nunca vai ao manifesto.
    """
    if resolucao not in RESOLUCOES_BIDIRECIONAL:
        raise ErroNuvem(
            f"nuvem: resolução de conflito {resolucao!r} desconhecida "
            f"(use {'/'.join(RESOLUCOES_BIDIRECIONAL)}); nada foi "
            "copiado nem apagado")
    if _mesmo_destino(primario, secundario):
        raise ErroNuvem(
            "nuvem: os dois lados da replicação bidirecional são o "
            f"mesmo destino ({primario.get('endereco')}); nada foi "
            "copiado")
    lados = []
    for rotulo, destino, cliente in (
            (rotulo_primario, primario, cliente_primario),
            (rotulo_secundario, secundario, cliente_secundario)):
        cli = cliente if cliente is not None else _cliente(destino)
        manifesto, etag, ilegivel = _ler_manifesto_etag(destino, cli)
        if ilegivel or not manifesto:
            raise ErroNuvem(
                f"nuvem: replicação bidirecional sem manifesto "
                f"legível no lado {rotulo} "
                f"({destino.get('endereco')}); nada foi copiado — "
                "publique a foto nos dois lados antes de sincronizar")
        lados.append({"rotulo": rotulo, "destino": destino,
                      "cliente": cli, "manifesto": manifesto,
                      "etag": etag})
    # assinatura por região (rodada 127): cada lado resolve a SUA
    # chave; assinatura (legada) vale para os dois lados sem
    # declaração própria; manifesto assinado sem declaração do
    # lado é downgrade silencioso (sincronizar sem conferir)
    from motor_lake.assinatura import (ErroAssinatura,
                                       resolver as _resolver_ass_bi,
                                       verificar as _verificar_ass_bi)
    avisos_graca = []
    for lado, cfg_ass in zip(
            lados, (assinatura_primario or assinatura,
                    assinatura_secundario or assinatura)):
        lado["assinatura"] = None
        if cfg_ass:
            try:
                lado["assinatura"] = _resolver_ass_bi(
                    cfg_ass,
                    f"replicação bidirecional lado {lado['rotulo']}")
            except ErroAssinatura as erro:
                raise ErroNuvem(str(erro)) from erro
            if _verificar_ass_bi(lado["manifesto"],
                                 lado["assinatura"]) != "valida":
                raise ErroNuvem(
                    "nuvem: a assinatura do manifesto do lado "
                    f"{lado['rotulo']} NÃO confere com a chave "
                    "declarada para esse lado (adulterado ou "
                    "chave trocada sem declarar a anterior); "
                    "nada foi copiado nem apagado")
            aviso_graca = _conferir_graca_rotacao(
                lado["manifesto"], lado["assinatura"],
                f"lado {lado['rotulo']}")
            if aviso_graca:
                avisos_graca.append(aviso_graca)
        elif isinstance(lado["manifesto"].get("assinatura"), dict):
            raise ErroNuvem(
                "nuvem: o manifesto do lado "
                f"{lado['rotulo']} tem assinatura, mas a "
                "sincronização não declarou a assinatura desse "
                "lado — sincronizar sem conferir/re-assinar "
                "invalidaria a assinatura em silêncio; declare "
                "nuvem.assinatura e "
                "replicacao_bidirecional[.regioes[]].assinatura "
                "com a chave de cada região. Nada foi copiado")
    trava_declarada = None
    if retencao_legal:
        from motor_lake.retencao_legal import (ErroRetencaoLegal,
                                               resolver)
        try:
            trava_declarada = resolver(
                retencao_legal, "replicação bidirecional")
        except ErroRetencaoLegal as erro:
            raise ErroNuvem(str(erro)) from erro
    if not preservar_retencao_legal:
        raise ErroNuvem(
            "nuvem: preservar_retencao_legal false na replicação "
            "bidirecional copiaria objeto retido sem a trava "
            "(downgrade silencioso); nada foi copiado")
    # KMS por região: cada lado resolve a SUA chave antes de copiar;
    # manifesto que declara criptografia sem declaração do lado é
    # downgrade silencioso (a cópia sairia com o padrão do bucket)
    from motor_lake.criptografia import (ErroCriptografia,
                                         confere as _confere_cripto,
                                         resolver as _resolver_cripto)
    for lado, cfg_cripto in zip(
            lados, (criptografia_primario, criptografia_secundario)):
        lado["criptografia"] = None
        if cfg_cripto:
            try:
                lado["criptografia"] = _resolver_cripto(
                    cfg_cripto,
                    f"replicação bidirecional lado {lado['rotulo']}")
            except ErroCriptografia as erro:
                raise ErroNuvem(str(erro)) from erro
            if not hasattr(lado["cliente"], "criptografia_objeto"):
                raise ErroNuvem(
                    "nuvem: criptografia declarada para o lado "
                    f"{lado['rotulo']}, mas este cliente não sabe "
                    "aplicar/conferir; nada foi copiado")
        elif isinstance(lado["manifesto"].get("criptografia"), dict):
            raise ErroNuvem(
                "nuvem: o manifesto do lado "
                f"{lado['rotulo']} declara criptografia "
                f"({lado['manifesto']['criptografia'].get('modo')}), "
                "mas a sincronização não declarou a criptografia "
                "desse lado — a cópia sairia com o padrão do bucket "
                "e o manifesto novo afirmaria KMS sem ser; declare "
                "nuvem.criptografia e "
                "replicacao_bidirecional[.regioes[]].criptografia "
                "com a chave de cada região. Nada foi copiado")
    # arquivamento frio por região (rodada 112): mesma trava do KMS
    # — classe é de cada lado; manifesto que declara sem declaração
    # do lado é downgrade silencioso (cópia quente afirmando fria)
    from motor_lake.arquivamento import (
        ErroArquivamento, confere as _confere_arq,
        precisa_restauracao as _precisa_restauracao,
        registro as _registro_arq,
        resolver as _resolver_arq)
    for lado, cfg_arq in zip(
            lados, (arquivamento_primario, arquivamento_secundario)):
        lado["arquivamento"] = None
        if cfg_arq:
            try:
                lado["arquivamento"] = _resolver_arq(
                    cfg_arq,
                    f"replicação bidirecional lado {lado['rotulo']}")
            except ErroArquivamento as erro:
                raise ErroNuvem(str(erro)) from erro
            if not hasattr(lado["cliente"], "classe_objeto"):
                raise ErroNuvem(
                    "nuvem: arquivamento declarado para o lado "
                    f"{lado['rotulo']}, mas este cliente não sabe "
                    "aplicar/conferir a classe; nada foi copiado")
        elif isinstance(lado["manifesto"].get("arquivamento"), dict):
            raise ErroNuvem(
                "nuvem: o manifesto do lado "
                f"{lado['rotulo']} declara arquivamento "
                f"({lado['manifesto']['arquivamento'].get('classe')}"
                "), mas a sincronização não declarou o "
                "arquivamento desse lado — a cópia sairia quente "
                "e o manifesto novo afirmaria a classe fria sem "
                "ser; declare nuvem.arquivamento e "
                "replicacao_bidirecional[.regioes[]].arquivamento "
                "com a classe de cada região. Nada foi copiado")
    # vacuum por região (rodada 117): regra é de cada lado;
    # manifesto que declara sem declaração do lado é regra
    # afirmada e nunca aplicada ali (foto velha para sempre)
    from motor_lake.vacuum import (ErroVacuum,
                                   resolver as _resolver_vacuum)
    for lado, cfg_vacuum in zip(
            lados, (vacuum_primario, vacuum_secundario)):
        lado["vacuum"] = None
        if cfg_vacuum:
            try:
                lado["vacuum"] = _resolver_vacuum(
                    cfg_vacuum,
                    f"replicação bidirecional lado "
                    f"{lado['rotulo']} vacuum")
            except ErroVacuum as erro:
                raise ErroNuvem(str(erro)) from erro
        elif isinstance(lado["manifesto"].get("vacuum"), dict):
            raise ErroNuvem(
                "nuvem: o manifesto do lado "
                f"{lado['rotulo']} declara vacuum "
                f"({lado['manifesto']['vacuum']}), mas a "
                "sincronização não declarou o vacuum desse "
                "lado — a regra seria afirmada no manifesto "
                "novo sem nunca limpar versão antiga ali; "
                "declare retencao.vacuum e "
                "replicacao_bidirecional[.regioes[]].vacuum "
                "com a regra de cada região. Nada foi copiado")
    # compaction por região (rodada 122): regra é de cada lado;
    # manifesto que declara sem declaração do lado é regra
    # afirmada e nunca aplicada ali (arquivo pequeno para sempre)
    from motor_lake.compaction import (
        ErroCompaction, resolver_espelho as _resolver_compaction)
    for lado, cfg_compaction in zip(
            lados, (compaction_primario, compaction_secundario)):
        lado["compaction"] = None
        if cfg_compaction:
            try:
                lado["compaction"] = _resolver_compaction(
                    cfg_compaction,
                    f"replicação bidirecional lado "
                    f"{lado['rotulo']} compaction")
            except ErroCompaction as erro:
                raise ErroNuvem(str(erro)) from erro
        elif isinstance(lado["manifesto"].get("compaction"),
                        dict):
            raise ErroNuvem(
                "nuvem: o manifesto do lado "
                f"{lado['rotulo']} declara compaction "
                f"({lado['manifesto']['compaction']}), mas a "
                "sincronização não declarou a compaction desse "
                "lado — a regra seria afirmada no manifesto "
                "novo sem nunca consolidar arquivo pequeno "
                "ali; declare nuvem.compaction e "
                "replicacao_bidirecional[.regioes[]].compaction "
                "com a regra de cada região. Nada foi copiado")
    # objeto arquivado: pede a restauração de TODOS de uma vez
    # (parar no primeiro faria a pessoa rodar N vezes, uma por
    # objeto) e só então para nomeando a lista inteira
    arquivados = []
    for lado in lados:
        if not hasattr(lado["cliente"], "classe_objeto"):
            continue
        for relativo, entrada in sorted(
                (lado["manifesto"].get("arquivos") or {}).items()):
            chave = (entrada or {}).get("chave")
            if not chave:
                continue
            encontrada = lado["cliente"].classe_objeto(chave)
            if not encontrada or not _precisa_restauracao(
                    encontrada.get("classe")) \
                    or encontrada.get("restaurado_ate"):
                continue
            if not encontrada.get("restauracao_em_andamento") \
                    and hasattr(lado["cliente"], "restaurar"):
                restauracao = (lado.get("arquivamento") or {}
                               ).get("restauracao") or {}
                try:
                    lado["cliente"].restaurar(
                        chave, dias=restauracao.get("dias", 7),
                        velocidade=restauracao.get(
                            "velocidade", "padrao"))
                except Exception as erro:  # noqa: BLE001
                    raise ErroNuvem(
                        "nuvem: não consegui pedir a restauração "
                        f"de '{relativo}' do lado {lado['rotulo']} "
                        f"(classe {encontrada.get('classe')}): "
                        f"{erro}; nada foi copiado nem apagado"
                    ) from erro
            arquivados.append(
                f"'{relativo}' (lado {lado['rotulo']}, classe "
                f"{encontrada.get('classe')})")
    if arquivados:
        raise ErroNuvem(
            "nuvem: objeto(s) arquivado(s) ainda sem restauração "
            "pronta: " + ", ".join(arquivados)
            + " — restauração pedida/em andamento; sincronizar "
            "espera ficar pronta (horas, conforme a velocidade "
            "declarada) e nada foi copiado nem apagado — rode de "
            "novo depois")
    # pré-conferência inteira: todo objeto dos dois manifestos existe
    # e confere com o hash antes de copiar qualquer um
    for lado in lados:
        lado["dados"] = {}
        for relativo, entrada in sorted(
                (lado["manifesto"].get("arquivos") or {}).items()):
            chave = (entrada or {}).get("chave")
            # objeto arquivado não lê na hora: pedir restauração e
            # parar nomeando, em vez do erro cru do provedor no get
            if chave and hasattr(lado["cliente"], "classe_objeto"):
                encontrada = lado["cliente"].classe_objeto(chave)
                if encontrada and _precisa_restauracao(
                        encontrada.get("classe")) \
                        and not encontrada.get("restaurado_ate"):
                    restauracao = (lado.get("arquivamento") or {}
                                   ).get("restauracao") or {}
                    pedida = bool(encontrada.get(
                        "restauracao_em_andamento"))
                    if not pedida and hasattr(
                            lado["cliente"], "restaurar"):
                        try:
                            lado["cliente"].restaurar(
                                chave,
                                dias=restauracao.get("dias", 7),
                                velocidade=restauracao.get(
                                    "velocidade", "padrao"))
                            pedida = True
                        except Exception as erro:  # noqa: BLE001
                            raise ErroNuvem(
                                "nuvem: não consegui pedir a "
                                f"restauração de '{relativo}' do "
                                f"lado {lado['rotulo']} (classe "
                                f"{encontrada.get('classe')}): "
                                f"{erro}; nada foi copiado nem "
                                "apagado") from erro
                    raise ErroNuvem(
                        f"nuvem: objeto '{relativo}' do lado "
                        f"{lado['rotulo']} está arquivado (classe "
                        f"{encontrada.get('classe')}) e ainda não "
                        "foi restaurado — "
                        + ("restauração já em andamento"
                           if pedida else
                           "restauração pedida agora")
                        + "; sincronizar espera a restauração "
                        "ficar pronta (horas, conforme a "
                        "velocidade declarada) e nada foi copiado "
                        "nem apagado — rode de novo depois")
            dados = lado["cliente"].get(chave) if chave else None
            if dados is None:
                raise ErroNuvem(
                    f"nuvem: objeto '{relativo}' do lado "
                    f"{lado['rotulo']} não existe no bucket; nada "
                    "foi copiado e nenhum manifesto foi trocado")
            if (entrada or {}).get("sha256") and hashlib.sha256(
                    dados).hexdigest() != entrada["sha256"]:
                raise ErroNuvem(
                    f"nuvem: objeto '{relativo}' do lado "
                    f"{lado['rotulo']} não confere com o hash do "
                    "manifesto; nada foi copiado")
            lado["dados"][relativo] = dados
            lado.setdefault("travas", {})[relativo] = (
                _trava_da_origem(lado["cliente"].retencao_objeto(chave))
                if preservar_retencao_legal and hasattr(
                    lado["cliente"], "retencao_objeto") else None)
    arquivos = [{rel: hashlib.sha256(dados).hexdigest()
                 for rel, dados in lado["dados"].items()}
                for lado in lados]
    todos = sorted(set(arquivos[0]) | set(arquivos[1]))
    conflitos = [rel for rel in todos
                 if rel in arquivos[0] and rel in arquivos[1]
                 and arquivos[0][rel] != arquivos[1][rel]]
    # vencedor declarado por conflito (manual/empate: ninguém vence)
    vencedor = {}
    aviso = "; ".join(avisos_graca) if avisos_graca else None
    if conflitos and resolucao != "manual":
        if resolucao == "primario_vence":
            vencedor = {rel: 0 for rel in conflitos}
        elif resolucao == "secundario_vence":
            vencedor = {rel: 1 for rel in conflitos}
        else:  # mais_recente: gerado_em dos manifestos decide
            datas = []
            for lado in lados:
                bruto = str(lado["manifesto"].get("gerado_em") or "")
                try:
                    datas.append(datetime.fromisoformat(
                        bruto.replace("Z", "+00:00")))
                except ValueError:
                    datas.append(None)
            if datas[0] and datas[1] and datas[0] != datas[1]:
                indice = 0 if datas[0] > datas[1] else 1
                vencedor = {rel: indice for rel in conflitos}
            else:
                aviso = ((aviso + "; ") if aviso else "") + (
                    "resolução mais_recente sem gerado_em "
                         "comparável nos dois manifestos: conflito "
                         "tratado como manual, sem adivinhar vencedor")
    # foto final por lado: união; conflito sem vencedor mantém o seu
    finais = []
    for indice in (0, 1):
        final = {}
        for rel in todos:
            if rel in vencedor:
                final[rel] = arquivos[vencedor[rel]][rel]
            elif rel in arquivos[indice]:
                final[rel] = arquivos[indice][rel]
            else:
                final[rel] = arquivos[1 - indice][rel]
        finais.append(final)
    # trava desejada por arquivo: a mais forte entre os dois lados e
    # a declarada — conflito resolvido não pode rebaixar a retenção
    # do perdedor nem a do vencedor
    travas_desejadas = {}
    for rel in todos:
        travas_desejadas[rel] = _trava_mais_forte(
            trava_declarada,
            lados[0].get("travas", {}).get(rel),
            lados[1].get("travas", {}).get(rel))
    retidos = sorted(rel for rel, trava in travas_desejadas.items()
                     if trava)
    # objeto já convergido mas sem a trava neste lado precisa de
    # recópia com trava (hash igual não é retenção igual)
    from motor_lake.retencao_legal import confere as _confere_trava
    sem_trava = [set(), set()]
    for indice, lado in enumerate(lados):
        for rel in todos:
            if rel in vencedor and vencedor[rel] != indice:
                continue
            if arquivos[indice].get(rel) != finais[indice][rel]:
                continue
            chave_atual = lado["manifesto"]["arquivos"][rel]["chave"]
            trava = travas_desejadas[rel]
            if trava:
                encontrada = (
                    lado["cliente"].retencao_objeto(chave_atual)
                    if hasattr(lado["cliente"],
                               "retencao_objeto") else None)
                if not _confere_trava(trava, encontrada):
                    sem_trava[indice].add(rel)
            # convergido com a chave da outra região (ou sem KMS):
            # hash igual não é criptografia igual — recopia com a
            # chave deste lado
            cripto_lado = lado.get("criptografia")
            if cripto_lado and not _confere_cripto(
                    cripto_lado,
                    lado["cliente"].criptografia_objeto(chave_atual)):
                sem_trava[indice].add(rel)
            # convergido quente onde a região declara frio: hash
            # igual não é classe igual — recopia na classe do lado
            arq_lado = lado.get("arquivamento")
            if arq_lado and not _confere_arq(
                    arq_lado,
                    lado["cliente"].classe_objeto(chave_atual)):
                sem_trava[indice].add(rel)
    if retidos:
        for indice, lado in enumerate(lados):
            if not hasattr(lado["cliente"], "retencao_objeto"):
                raise ErroNuvem(
                    "nuvem: objeto sob retenção legal ("
                    + ", ".join(retidos[:3])
                    + f"), mas o cliente do lado {lado['rotulo']} "
                    "não sabe aplicar/conferir a trava; nada foi "
                    "copiado (cópia sem trava seria downgrade "
                    "silencioso da retenção)")
    def _vacuum_lados(manifestos_finais):
        # só depois de convergir: conflito manual não limpa nada
        # (versão antiga pode ser o lado do conflito)
        resultados = {}
        for lado, manifesto_final in zip(lados,
                                         manifestos_finais):
            if not lado.get("vacuum"):
                continue
            from motor_lake.vacuum import aplicar_regra
            try:
                resultados[lado["rotulo"]] = aplicar_regra(
                    lado["destino"], lado["cliente"],
                    manifesto_final, lado["vacuum"])
            except Exception as erro:  # noqa: BLE001
                resultados[lado["rotulo"]] = {
                    "aviso": ("vacuum do lado "
                              f"{lado['rotulo']} falhou ({erro}); "
                              "a sincronização convergiu e "
                              "nenhuma versão foi apagada por "
                              "ele nesta rodada")}
        return resultados

    def _dados_finais_lado(indice):
        dados_finais = {}
        for rel in todos:
            origem = vencedor.get(rel, indice
                                  if rel in arquivos[indice]
                                  else 1 - indice)
            dados_finais[rel] = lados[origem]["dados"][rel]
        return dados_finais

    def _compaction_lados():
        # só depois de convergir: conflito manual não compacta
        # nada (arquivo pequeno pode ser o lado do conflito);
        # cada lado consolida os próprios pequenos com a
        # chave/classe/trava DESTA região, sem apagar original
        resultados = {}
        for indice, lado in enumerate(lados):
            if not lado.get("compaction"):
                continue
            from motor_lake.compaction import aplicar_espelho
            trava_lado = _trava_mais_forte(
                trava_declarada, *travas_desejadas.values())
            try:
                resultados[lado["rotulo"]] = aplicar_espelho(
                    lado["destino"], lado["cliente"],
                    _dados_finais_lado(indice), lado["compaction"],
                    criptografia=lado.get("criptografia"),
                    arquivamento=lado.get("arquivamento"),
                    retencao_legal=trava_lado)
            except Exception as erro:  # noqa: BLE001
                resultados[lado["rotulo"]] = {
                    "aviso": ("compaction do lado "
                              f"{lado['rotulo']} falhou ({erro}); "
                              "a sincronização convergiu e "
                              "nenhum arquivo foi apagado por "
                              "ela nesta rodada")}
        return resultados

    vacuum_divergente = any(
        lado.get("vacuum") and lado["manifesto"].get("vacuum")
        != lado["vacuum"] for lado in lados)
    compaction_divergente = any(
        lado.get("compaction")
        and lado["manifesto"].get("compaction")
        != lado["compaction"] for lado in lados)
    if finais[0] == arquivos[0] and finais[1] == arquivos[1] \
            and not sem_trava[0] and not sem_trava[1] \
            and not vacuum_divergente \
            and not compaction_divergente:
        resultado_cedo = {
            "estado": "conflito" if conflitos else "sincronizada",
            "resolucao": resolucao, "conflitos": conflitos,
            "copiados": [], "retidos_legalmente": retidos,
            "retencao_preservada": True,
            "criptografia_preservada": True,
            "arquivamento_preservado": True,
            **({"aviso": aviso} if aviso else {})}
        if not conflitos:
            vacuos = _vacuum_lados(
                [lado["manifesto"] for lado in lados])
            if vacuos:
                resultado_cedo["vacuum"] = vacuos
                resultado_cedo["vacuum_preservado"] = True
            compactados = _compaction_lados()
            if compactados:
                resultado_cedo["compaction"] = compactados
                resultado_cedo["compaction_preservada"] = True
        resultado_cedo["assinatura_preservada"] = True
        return resultado_cedo
    impressao = hashlib.sha256(json.dumps(
        finais, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    versao_sinc = f"sinc-{impressao}"
    copiados = []
    preservados = []
    entradas_lados = []

    def _put_lado(lado, chave, dados, trava_rel, rel):
        """Cópia com chave/classe DA REGIÃO DE DESTINO, conferida."""
        cripto_lado = lado.get("criptografia")
        arq_lado = lado.get("arquivamento")
        try:
            lado["cliente"].put(
                chave, dados,
                **({"criptografia": cripto_lado}
                   if cripto_lado else {}),
                **({"arquivamento": arq_lado}
                   if arq_lado else {}),
                **({"retencao_legal": trava_rel}
                   if trava_rel else {}))
        except Exception as erro:  # noqa: BLE001 - permissão nomeada
            if cripto_lado and cripto_lado["modo"] == "kms":
                raise ErroNuvem(
                    f"nuvem: objeto '{rel}' não subiu para o lado "
                    f"{lado['rotulo']} com a chave KMS declarada em "
                    f"{cripto_lado['chave_env']} ({erro}); confira "
                    "se a chave é DESTA região e se a credencial "
                    "tem kms:GenerateDataKey/kms:Encrypt nela — "
                    "nenhum manifesto foi trocado e nada foi "
                    "apagado") from erro
            raise
        if cripto_lado and not _confere_cripto(
                cripto_lado,
                lado["cliente"].criptografia_objeto(chave)):
            raise ErroNuvem(
                f"nuvem: objeto '{rel}' copiado para o lado "
                f"{lado['rotulo']} sem a criptografia declarada "
                f"({cripto_lado['modo']}"
                + (f", chave de {cripto_lado['chave_env']}"
                   if cripto_lado.get("chave_env") else "")
                + "); nenhum manifesto foi trocado e nada foi "
                "apagado")
        if arq_lado and not _confere_arq(
                arq_lado, lado["cliente"].classe_objeto(chave)):
            raise ErroNuvem(
                f"nuvem: objeto '{rel}' copiado para o lado "
                f"{lado['rotulo']} fora da classe de arquivamento "
                f"declarada ({arq_lado['classe']}); nenhum "
                "manifesto foi trocado e nada foi apagado")
    for indice, lado in enumerate(lados):
        destino = lado["destino"]
        base = (f"{destino['prefixo']}/"
                if destino.get("prefixo") else "")
        entradas = {}
        for rel in todos:
            hash_final = finais[indice][rel]
            if arquivos[indice].get(rel) == hash_final \
                    and rel not in sem_trava[indice]:
                entradas[rel] = lado["manifesto"]["arquivos"][rel]
                continue
            origem = vencedor.get(rel, 1 - indice)
            if rel in sem_trava[indice]:
                origem = indice
            dados = lados[origem]["dados"][rel]
            chave = f"{base}versoes/{versao_sinc}/{rel}"
            trava_rel = travas_desejadas[rel]
            _put_lado(lado, chave, dados, trava_rel, rel)
            if trava_rel and not _confere_trava(
                    trava_rel,
                    lado["cliente"].retencao_objeto(chave)):
                raise ErroNuvem(
                    f"nuvem: objeto '{rel}' copiado para o lado "
                    f"{lado['rotulo']} sem a retenção legal "
                    f"{trava_rel['modo']} (confira Object Lock/"
                    "política de imutabilidade do bucket); nenhum "
                    "manifesto foi trocado e nada foi apagado")
            if lado["cliente"].tamanho(chave) != len(dados):
                raise ErroNuvem(
                    f"nuvem: objeto '{rel}' chegou parcial no lado "
                    f"{lado['rotulo']}; nenhum manifesto foi trocado "
                    "e nada foi apagado — rode de novo")
            entradas[rel] = {"chave": chave, "tamanho": len(dados),
                             "sha256": hash_final}
            copiados.append(f"{rel} -> {lado['rotulo']}")
        # cópia perdedora preservada nos dois lados, nunca apagada
        for rel, indice_vencedor in vencedor.items():
            perdedor = 1 - indice_vencedor
            dados = lados[perdedor]["dados"][rel]
            chave = (f"{base}conflitos/{versao_sinc}/{rel}"
                     f".perdedor-{arquivos[perdedor][rel][:8]}")
            trava_rel = travas_desejadas[rel]
            _put_lado(lado, chave, dados, trava_rel, rel)
            if trava_rel and not _confere_trava(
                    trava_rel,
                    lado["cliente"].retencao_objeto(chave)):
                raise ErroNuvem(
                    f"nuvem: cópia perdedora de '{rel}' preservada "
                    f"no lado {lado['rotulo']} sem a retenção legal "
                    f"{trava_rel['modo']}; nenhum manifesto foi "
                    "trocado e nada foi apagado")
            preservados.append({"arquivo": rel,
                                "vencedor": lados[indice_vencedor]
                                ["rotulo"],
                                "lado": lado["rotulo"],
                                "chave": chave})
        entradas_lados.append(entradas)
    manifestos_novos = []
    for indice, lado in enumerate(lados):
        destino = lado["destino"]
        base = (f"{destino['prefixo']}/"
                if destino.get("prefixo") else "")
        novo = {k: v for k, v in lado["manifesto"].items()
                if k not in ("assinatura", "arquivos", "anterior",
                             "sincronizacao", "criptografia",
                             "arquivamento", "vacuum",
                             "compaction")}
        if lado.get("arquivamento"):
            # só a classe DESTA região; o manifesto em si fica
            # quente (ponteiro legível), como na publicação
            novo["arquivamento"] = _registro_arq(
                lado["arquivamento"])
        if lado.get("criptografia"):
            # modo + nome da variável da chave DESTA região, nunca id
            novo["criptografia"] = {
                "modo": lado["criptografia"]["modo"],
                "chave_env": lado["criptografia"]["chave_env"]}
        if lado.get("vacuum"):
            # só a regra DESTA região, aplicada após convergir
            novo["vacuum"] = dict(lado["vacuum"])
        if lado.get("compaction"):
            # só a regra DESTA região, aplicada após convergir
            novo["compaction"] = dict(lado["compaction"])
        novo.update({
            "versao": versao_sinc,
            "gerado_em": datetime.now(timezone.utc).isoformat(),
            "arquivos": entradas_lados[indice],
            "anterior": lado["manifesto"].get("versao"),
            "sincronizacao": {
                "resolucao": resolucao,
                "outro_lado": lados[1 - indice]["destino"]
                .get("endereco"),
                "regiao_outro_lado": lados[1 - indice]["destino"]
                .get("regiao"),
                "conflitos": [rel for rel in conflitos
                              if rel not in vencedor],
                "conflitos_resolvidos": [
                    p for p in preservados
                    if p["lado"] == lado["rotulo"]],
                "retencao_preservada": True,
                "criptografia_preservada": True,
                "arquivamento_preservado": True,
                "vacuum_preservado": True,
                "compaction_preservada": True,
                "assinatura_preservada": True,
                "retidos_legalmente": retidos}})
        manifestos_novos.append(novo)
        if lado.get("assinatura"):
            # re-assina com a chave DESTA região, nunca a do outro
            from motor_lake.assinatura import assinar
            novo = assinar(novo, lado["assinatura"])
        corpo = json.dumps(novo, ensure_ascii=False,
                           indent=1).encode("utf-8")
        chave_manifesto = f"{base}_manifesto.json"
        trava_manifesto = _trava_mais_forte(
            trava_declarada, *travas_desejadas.values())
        try:
            if hasattr(lado["cliente"], "put_se_etag"):
                try:
                    lado["cliente"].put_se_etag(
                        chave_manifesto, corpo, lado["etag"],
                        **({"criptografia": lado["criptografia"]}
                           if lado.get("criptografia") else {}),
                        **({"retencao_legal": trava_manifesto}
                           if trava_manifesto else {}))
                except _CondicionalNaoSuportado:
                    _trocar_conferindo(
                        lado["cliente"], destino, chave_manifesto,
                        corpo, lado["manifesto"], 1, 0,
                        lambda _s: None,
                        cripto=lado.get("criptografia"),
                        trava=trava_manifesto)
            else:
                _trocar_conferindo(lado["cliente"], destino,
                                   chave_manifesto, corpo,
                                   lado["manifesto"], 1, 0,
                                   lambda _s: None,
                                   cripto=lado.get("criptografia"),
                                   trava=trava_manifesto)
        except _ConflitoManifesto as erro:
            raise ErroNuvem(
                "nuvem: outra publicação trocou o manifesto do lado "
                f"{lado['rotulo']} durante a sincronização; nada "
                "foi apagado e a cópia perdedora continua "
                "preservada — rode de novo para convergir") from erro
    estado = ("conflito" if len(vencedor) < len(conflitos)
              else "sincronizada")
    resultado_final = {
        "estado": estado, "resolucao": resolucao,
        "versao": versao_sinc, "conflitos": conflitos,
        "copiados": copiados,
        "preservados": preservados,
        "retidos_legalmente": retidos,
        "retencao_preservada": True,
        "criptografia_preservada": True,
        "arquivamento_preservado": True,
        "assinatura_preservada": True,
        **({"aviso": aviso} if aviso else {})}
    if estado == "sincronizada":
        vacuos = _vacuum_lados(manifestos_novos)
        if vacuos:
            resultado_final["vacuum"] = vacuos
            resultado_final["vacuum_preservado"] = True
        compactados = _compaction_lados()
        if compactados:
            resultado_final["compaction"] = compactados
            resultado_final["compaction_preservada"] = True
    return resultado_final


def publicar_com_bidirecional(pastas: dict, destino: dict,
                              outro: dict | None,
                              resolucao: str = "manual",
                              cliente=None, cliente_outro=None,
                              **opcoes) -> dict:
    """Publica no primário e sincroniza com o outro lado.

    Falha/conflito na sincronização é nomeado no resultado sem
    desfazer a publicação nem apagar nada de nenhum lado."""
    if outro is not None and _mesmo_destino(destino, outro):
        raise ErroNuvem(
            "nuvem: o outro lado da replicação bidirecional é o "
            f"mesmo do espelho primário ({destino.get('endereco')}); "
            "nada foi publicado nem copiado")
    cripto_outro = opcoes.pop("criptografia_outro", None)
    arq_outro = opcoes.pop("arquivamento_outro", None)
    vacuum_outro = opcoes.pop("vacuum_outro", None)
    compaction_outro = opcoes.pop("compaction_outro", None)
    assinatura_outro = opcoes.pop("assinatura_outro", None)
    resultado = publicar_na_nuvem(pastas, destino, cliente=cliente,
                                  **opcoes)
    if outro is None:
        return resultado
    try:
        resultado["replicacao_bidirecional"] = sincronizar_bidirecional(
            destino, outro, resolucao=resolucao,
            cliente_primario=cliente, cliente_secundario=cliente_outro,
            assinatura=opcoes.get("assinatura"),
            retencao_legal=opcoes.get("retencao_legal"),
            criptografia_primario=opcoes.get("criptografia"),
            criptografia_secundario=cripto_outro,
            arquivamento_primario=opcoes.get("arquivamento"),
            arquivamento_secundario=arq_outro,
            vacuum_primario=opcoes.get("vacuum"),
            vacuum_secundario=vacuum_outro,
            compaction_primario=opcoes.get("compaction"),
            compaction_secundario=compaction_outro,
            assinatura_primario=opcoes.get("assinatura"),
            assinatura_secundario=assinatura_outro)
    except Exception as erro:  # noqa: BLE001 - parcial nomeada
        resultado["replicacao_bidirecional"] = {
            "estado": "falhou", "resolucao": resolucao,
            "endereco": outro.get("endereco"), "erro": str(erro),
            "aviso": ("a foto nova está vigente no espelho "
                      "primário e o outro lado continua na foto "
                      "dele; nada foi apagado de nenhum lado — "
                      "rode de novo para sincronizar")}
    return resultado


def destinos_bidirecional_regioes(projeto, nome_projeto) -> list:
    """Regiões de ``replicacao_bidirecional.regioes`` -> destinos.

    Mesmo contrato de ``destinos_regioes``: endereço só no ambiente,
    variável ausente devolve destino None para o chamador nomear a
    região sem sincronização (não finge convergência)."""
    cfg = replicacao_bidirecional_declarada(projeto) or {}
    destinos = []
    for cfg_regiao in cfg.get("regioes") or []:
        cfg_regiao = cfg_regiao if isinstance(cfg_regiao, dict) else {}
        variavel = str(cfg_regiao.get("destino_env") or "")
        valor = _env(variavel) if variavel else None
        destino = None
        if valor:
            destino = destino_do_projeto(destino_nuvem(valor),
                                         nome_projeto)
            destino["regiao"] = str(cfg_regiao.get("regiao") or "")
        destinos.append({
            "regiao": str(cfg_regiao.get("regiao") or ""),
            "destino_env": variavel,
            "atraso_maximo_minutos":
                cfg_regiao.get("atraso_maximo_minutos"),
            "criptografia": cfg_regiao.get("criptografia"),
            "arquivamento": cfg_regiao.get("arquivamento"),
            "vacuum": cfg_regiao.get("vacuum"),
            "compaction": cfg_regiao.get("compaction"),
            "assinatura": cfg_regiao.get("assinatura"),
            "destino": destino})
    return destinos


def sincronizar_bidirecional_regioes(destino: dict, regioes: list,
                                     resolucao: str = "manual",
                                     cliente=None,
                                     clientes_regioes=None,
                                     relogio=time.monotonic,
                                     assinatura=None,
                                     retencao_legal=None,
                                     criptografia=None,
                                     arquivamento=None,
                                     vacuum=None,
                                     compaction=None) -> list:
    """Sincroniza o primário com cada região declarada, em ordem.

    Rodada 97: antes, bidirecional era um destino só e regiões era
    cópia num sentido só — três regiões escrevendo divergiam e a
    republicação de uma apagava a versão da outra. Agora cada região
    sincroniza com o primário pela resolução declarada (conflito
    entre regiões aparece no par com o primário já convergido com a
    anterior; ``manual`` nomeia sem sobrescrever nenhum lado e o
    resto converge). Região repetida/no mesmo destino do primário
    reprova antes de copiar qualquer coisa. Falha ou conflito numa
    região é nomeado por região e não impede as outras; o atraso de
    cada sincronização é medido contra ``atraso_maximo_minutos`` —
    estourar sai ``sincronizada_com_atraso``/aviso, nunca silêncio:
    região atrasada lendo foto velha achando que é nova é o defeito.
    ``secundario_vence`` com várias regiões é recusado: "o secundário"
    seria cada região por vez e a última venceria as outras sem
    declaração."""
    if resolucao == "secundario_vence" and len(regioes) > 1:
        raise ErroNuvem(
            "nuvem: resolucao secundario_vence com várias regiões é "
            "ambígua (cada região venceria o primário por vez e a "
            "última apagaria a resolução das outras); declare manual, "
            "mais_recente ou primario_vence — nada foi copiado")
    clientes_regioes = clientes_regioes or {}
    vistos = []
    for regiao in regioes:
        destino_regiao = regiao.get("destino")
        if destino_regiao is None:
            continue
        if _mesmo_destino(destino, destino_regiao):
            raise ErroNuvem(
                "nuvem: o destino da região "
                f"'{regiao.get('regiao')}' é o mesmo do espelho "
                f"primário ({destino.get('endereco')}); nada foi "
                "copiado nem apagado")
        if any(_mesmo_destino(destino_regiao, outro)
               for outro in vistos):
            raise ErroNuvem(
                "nuvem: duas regiões declaradas apontam para o "
                f"mesmo destino ({destino_regiao.get('endereco')}); "
                "sincronizar duas vezes o mesmo lado esconderia o "
                "conflito entre regiões — nada foi copiado")
        vistos.append(destino_regiao)
    # passadas até estabilizar: arquivo que chega ao primário pela
    # última região só alcança a primeira na passada seguinte — uma
    # passada só deixaria região sem arquivo achando que convergiu
    estados_por_regiao = {}
    ordem = []
    for regiao in regioes:
        chave_regiao = regiao.get("regiao")
        if chave_regiao not in estados_por_regiao:
            ordem.append(chave_regiao)
            estados_por_regiao[chave_regiao] = None
    for _passada in range(max(1, len(regioes) + 1)):
        copiou_na_passada = False
        for regiao in regioes:
            destino_regiao = regiao.get("destino")
            base_estado = {
                "regiao": regiao.get("regiao"),
                "regiao_origem": destino.get("regiao"),
                "resolucao": resolucao,
                "atraso_maximo_minutos":
                    regiao.get("atraso_maximo_minutos")}
            anterior = estados_por_regiao[regiao.get("regiao")]
            if anterior and anterior["estado"] in (
                    "nao_configurada", "falhou"):
                continue
            if destino_regiao is None:
                estados_por_regiao[regiao.get("regiao")] = {
                    **base_estado, "estado": "nao_configurada",
                    "aviso": (
                        "sincronização bidirecional com a região "
                        f"'{regiao.get('regiao')}' declarada, mas a "
                        f"variável {regiao.get('destino_env')} não "
                        "está no .env: esta região não convergiu e "
                        "continua na foto dela")}
                continue
            inicio = relogio()
            try:
                resultado = sincronizar_bidirecional(
                    destino, destino_regiao, resolucao=resolucao,
                    cliente_primario=cliente,
                    cliente_secundario=clientes_regioes.get(
                        regiao.get("regiao")),
                    assinatura=assinatura,
                    retencao_legal=retencao_legal,
                    criptografia_primario=criptografia,
                    criptografia_secundario=regiao.get(
                        "criptografia"),
                    arquivamento_primario=arquivamento,
                    arquivamento_secundario=regiao.get(
                        "arquivamento"),
                    vacuum_primario=vacuum,
                    vacuum_secundario=regiao.get("vacuum"),
                    compaction_primario=compaction,
                    compaction_secundario=regiao.get(
                        "compaction"),
                    assinatura_primario=assinatura,
                    assinatura_secundario=regiao.get(
                        "assinatura"),
                    rotulo_primario=destino.get("regiao")
                    or "primario",
                    rotulo_secundario=regiao.get("regiao")
                    or "secundario")
                atraso = round(max(0.0, relogio() - inicio), 3)
                if resultado.get("copiados"):
                    copiou_na_passada = True
                estado = {**base_estado,
                          "endereco": destino_regiao.get("endereco"),
                          "atraso_segundos": atraso, **resultado}
                if anterior:
                    estado["copiados"] = (
                        list(anterior.get("copiados") or [])
                        + list(resultado.get("copiados") or []))
                    estado["atraso_segundos"] = round(
                        float(anterior.get("atraso_segundos") or 0)
                        + atraso, 3)
                    conflitos_ant = list(
                        anterior.get("conflitos") or [])
                    for conflito in resultado.get("conflitos") or []:
                        if conflito not in conflitos_ant:
                            conflitos_ant.append(conflito)
                    estado["conflitos"] = conflitos_ant
                estados_por_regiao[regiao.get("regiao")] = estado
            except Exception as erro:  # noqa: BLE001 - parcial
                estados_por_regiao[regiao.get("regiao")] = {
                    **base_estado, "estado": "falhou",
                    "endereco": destino_regiao.get("endereco"),
                    "atraso_segundos": round(
                        max(0.0, relogio() - inicio), 3),
                    "erro": str(erro),
                    "aviso": (
                        "o primário e as outras regiões seguem; a "
                        f"região '{regiao.get('regiao')}' continua "
                        "na foto dela, sem nada apagado de nenhum "
                        "lado — rode de novo para convergir")}
        if not copiou_na_passada:
            break
    estados = []
    for chave_regiao in ordem:
        estado = estados_por_regiao[chave_regiao]
        if estado is None:
            continue
        maximo = estado.get("atraso_maximo_minutos")
        atraso = estado.get("atraso_segundos")
        if isinstance(maximo, (int, float)) \
                and isinstance(atraso, (int, float)) \
                and atraso > maximo * 60:
            aviso_atraso = (
                f"a região '{estado.get('regiao')}' sincronizou "
                f"em {atraso:.0f}s, acima do atraso máximo "
                f"declarado de {maximo} minuto(s): quem lia dela "
                "ficou com a foto anterior por mais tempo que o "
                "combinado")
            if estado["estado"] == "sincronizada":
                estado["estado"] = "sincronizada_com_atraso"
            estado["aviso"] = (estado.get("aviso") + "; "
                               if estado.get("aviso") else "") \
                + aviso_atraso
        estados.append(estado)
    return estados

def publicar_com_bidirecional_regioes(pastas: dict, destino: dict,
                                      regioes: list,
                                      resolucao: str = "manual",
                                      cliente=None,
                                      clientes_regioes=None,
                                      **opcoes) -> dict:
    """Publica no primário e sincroniza com cada região declarada."""
    # destino repetido reprova antes de publicar qualquer coisa
    vistos = []
    for regiao in regioes:
        destino_regiao = regiao.get("destino")
        if destino_regiao is None:
            continue
        if _mesmo_destino(destino, destino_regiao) or any(
                _mesmo_destino(destino_regiao, outro)
                for outro in vistos):
            raise ErroNuvem(
                "nuvem: região bidirecional no mesmo destino do "
                "primário ou de outra região "
                f"({destino_regiao.get('endereco')}); nada foi "
                "publicado nem copiado")
        vistos.append(destino_regiao)
    resultado = publicar_na_nuvem(pastas, destino, cliente=cliente,
                                  **opcoes)
    resultado["replicacao_bidirecional_regioes"] = \
        sincronizar_bidirecional_regioes(
            destino, regioes, resolucao=resolucao, cliente=cliente,
            clientes_regioes=clientes_regioes,
            assinatura=opcoes.get("assinatura"),
            retencao_legal=opcoes.get("retencao_legal"),
            criptografia=opcoes.get("criptografia"),
            arquivamento=opcoes.get("arquivamento"),
            vacuum=opcoes.get("vacuum"),
            compaction=opcoes.get("compaction"))
    return resultado


def publicar_com_replicacao_objetos(pastas: dict, destino: dict,
                                    destino_objetos: dict | None,
                                    cliente=None,
                                    cliente_objetos=None,
                                    **opcoes) -> dict:
    """Publica no primário e copia os objetos para o outro bucket.

    Falha na cópia é parcial e nomeada (``replicacao_objetos.estado
    == "falhou"``): primário vigente, manifesto do destino sem troca
    e origem nunca apagada para compensar."""
    if destino_objetos is not None and _mesmo_destino(
            destino, destino_objetos):
        raise ErroNuvem(
            "nuvem: o destino da replicação de objetos é o mesmo do "
            f"espelho primário ({destino.get('endereco')}); nada foi "
            "publicado nem copiado")
    resultado = publicar_na_nuvem(pastas, destino, cliente=cliente,
                                  **opcoes)
    if destino_objetos is None:
        return resultado
    try:
        copia = replicar_objetos(
            destino, destino_objetos, cliente_origem=cliente,
            cliente_destino=cliente_objetos,
            assinatura=opcoes.get("assinatura"),
            retencao_legal=opcoes.get("retencao_legal"))
        resultado["replicacao_objetos"] = copia
    except Exception as erro:  # noqa: BLE001 - falha parcial nomeada
        resultado["replicacao_objetos"] = {
            "estado": "falhou",
            "endereco": destino_objetos.get("endereco"),
            "versao_origem": resultado["versao"],
            "erro": str(erro),
            "aviso": ("a foto nova está vigente no espelho "
                      "primário e o bucket de destino continua na "
                      "foto anterior inteira (manifesto dele não foi "
                      "trocado); nada da origem foi apagado — rode "
                      "de novo para completar a cópia")}
    return resultado


def regioes_declaradas(projeto) -> list:
    """Declaração ``nuvem.replicacao_regioes`` do projeto (ou [])."""
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return []
    regioes = nuvem.get("replicacao_regioes")
    return regioes if isinstance(regioes, list) else []


def regiao_primaria(projeto) -> str | None:
    nuvem = (projeto or {}).get("nuvem")
    if isinstance(nuvem, dict) and nuvem.get("regiao"):
        return str(nuvem["regiao"])
    return None


def destinos_regioes(projeto, nome_projeto) -> list:
    """Regiões declaradas -> [{regiao, destino_env,
    atraso_maximo_minutos, destino|None}].

    Endereço de cada região mora na variável de ambiente declarada;
    variável ausente devolve destino None (o chamador nomeia a
    região sem cópia — declarado sem endereço não finge réplica)."""
    destinos = []
    for cfg in regioes_declaradas(projeto):
        cfg = cfg if isinstance(cfg, dict) else {}
        variavel = str(cfg.get("destino_env") or "")
        valor = _env(variavel) if variavel else None
        destino = None
        if valor:
            destino = destino_do_projeto(destino_nuvem(valor),
                                         nome_projeto)
            destino["regiao"] = str(cfg.get("regiao") or "")
        destinos.append({
            "regiao": str(cfg.get("regiao") or ""),
            "destino_env": variavel,
            "atraso_maximo_minutos":
                cfg.get("atraso_maximo_minutos"),
            "destino": destino})
    return destinos


def publicar_com_regioes(pastas: dict, destino: dict,
                         regioes: list, cliente=None,
                         clientes_regioes=None,
                         relogio=time.monotonic, **opcoes) -> dict:
    """Publica no primário e replica a mesma foto em cada região.

    Réplica no mesmo destino do primário (ou duas regiões no mesmo
    destino) reprova ANTES de publicar qualquer coisa. Falha numa
    região é parcial e nomeada (``estado == "falhou"``): o primário
    e as outras regiões continuam, o manifesto anterior da região
    que falhou continua apontando a foto anterior inteira e NADA da
    origem é apagado. O atraso de cada região é medido e comparado
    com ``atraso_maximo_minutos`` declarado: estourar não desfaz a
    cópia, mas o estado sai ``replicada_com_atraso`` com aviso —
    réplica atrasada em silêncio é foto velha achando que é nova.
    O manifesto de cada réplica nomeia região, região de origem e
    versão de origem."""
    clientes_regioes = clientes_regioes or {}
    vistos = []
    for regiao in regioes:
        destino_regiao = regiao.get("destino")
        if destino_regiao is None:
            continue
        if _mesmo_destino(destino, destino_regiao):
            raise ErroNuvem(
                "nuvem: o destino da região "
                f"'{regiao.get('regiao')}' é o mesmo do espelho "
                f"primário ({destino.get('endereco')}); réplica "
                "entre regiões precisa ser outro bucket/container "
                "ou prefixo — nada foi publicado nem apagado")
        if any(_mesmo_destino(destino_regiao, outro)
               for outro in vistos):
            raise ErroNuvem(
                "nuvem: duas regiões declaradas apontam para o "
                f"mesmo destino ({destino_regiao.get('endereco')}); "
                "cada região precisa do seu bucket/container — "
                "nada foi publicado nem apagado")
        vistos.append(destino_regiao)
    resultado = publicar_na_nuvem(pastas, destino, cliente=cliente,
                                  **opcoes)
    estados = []
    for regiao in regioes:
        destino_regiao = regiao.get("destino")
        base_estado = {
            "regiao": regiao.get("regiao"),
            "regiao_origem": destino.get("regiao"),
            "versao_origem": resultado["versao"],
            "atraso_maximo_minutos":
                regiao.get("atraso_maximo_minutos")}
        if destino_regiao is None:
            estados.append({**base_estado,
                            "estado": "nao_configurada",
                            "aviso": (
                                "replicação para a região "
                                f"'{regiao.get('regiao')}' declarada, "
                                "mas a variável "
                                f"{regiao.get('destino_env')} não "
                                "está no .env: a foto subiu no "
                                "primário e nas outras regiões, "
                                "sem cópia nesta")})
            continue
        inicio = relogio()
        try:
            replica = publicar_na_nuvem(
                pastas, destino_regiao,
                cliente=clientes_regioes.get(regiao.get("regiao")),
                manifesto_extra={"replicacao": {
                    "origem": destino.get("endereco"),
                    "versao_origem": resultado["versao"],
                    "regiao": regiao.get("regiao"),
                    "regiao_origem": destino.get("regiao"),
                    "atraso_maximo_minutos":
                        regiao.get("atraso_maximo_minutos")}},
                **opcoes)
            atraso = round(max(0.0, relogio() - inicio), 3)
            maximo = regiao.get("atraso_maximo_minutos")
            estado = {**base_estado,
                      "endereco": destino_regiao.get("endereco"),
                      "versao": replica["versao"],
                      "arquivos": replica["arquivos"],
                      "atraso_segundos": atraso,
                      "limpeza": replica.get("limpeza")}
            if isinstance(maximo, (int, float)) \
                    and atraso > maximo * 60:
                estado["estado"] = "replicada_com_atraso"
                estado["aviso"] = (
                    f"a região '{regiao.get('regiao')}' replicou "
                    f"em {atraso:.0f}s, acima do atraso máximo "
                    f"declarado de {maximo} minuto(s): a cópia "
                    "está íntegra, mas quem lê dela ficou com a "
                    "foto anterior por mais tempo que o combinado")
            else:
                estado["estado"] = "replicada"
            estados.append(estado)
        except Exception as erro:  # noqa: BLE001 - falha parcial
            estados.append({**base_estado,
                            "estado": "falhou",
                            "endereco":
                                destino_regiao.get("endereco"),
                            "atraso_segundos": round(
                                max(0.0, relogio() - inicio), 3),
                            "erro": str(erro),
                            "aviso": (
                                "a foto nova está vigente no "
                                "espelho primário e a região "
                                f"'{regiao.get('regiao')}' continua "
                                "na foto anterior inteira "
                                "(manifesto dela não foi trocado); "
                                "nada da origem foi apagado — rode "
                                "de novo para replicar a foto "
                                "atual")})
    resultado["replicacao_regioes"] = estados
    return resultado


def ler_manifesto(destino: dict, cliente=None) -> dict | None:
    cliente = cliente if cliente is not None else _cliente(destino)
    manifesto, _etag, _ilegivel = _ler_manifesto_etag(destino, cliente)
    return manifesto
