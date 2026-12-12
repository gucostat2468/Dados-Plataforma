"""Leitor unificado e flexível de fontes para o motor_lake (Fase 5).

Cada cliente entrega dado de um jeito; a variação é absorvida aqui, sem o
restante da esteira precisar mudar:

- CSV: separador detectado entre ``; , \\t |`` e codificação entre
  utf-8-sig/utf-8/cp1252/latin-1, escolhendo a leitura mais consistente.
- Excel (.xlsx/.xlsm/.xls): aba por nome ou índice, cabeçalho fora da
  primeira linha e remoção opcional da linha de total/subtotal.
- JSON: lista de registros, objeto com lista dentro (caminho declarável
  em ``lista``, ex.: ``dados.itens``) e NDJSON (.jsonl/.ndjson).
- Parquet: leitura direta.

Toda leitura devolve ``metadados`` (formato, separador/codificação/aba,
hash SHA-256 e tamanho do arquivo) para o registro de linhagem
(ingestao/linhagem.py): de onde veio, quando foi lido e com qual regra.
"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

CODIFICACOES = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
SEPARADORES = (";", ",", "\t", "|")
_ROTULO_TOTAL = re.compile(r"^\s*(total|subtotal|total geral|geral)\b", re.IGNORECASE)


class ArquivoIlegivel(Exception):
    """Arquivo corrompido, vazio ou em formato que não pôde ser lido."""


@dataclass
class PlanilhaLida:
    """Leitura de uma fonte. Os dados vivem no DataFrame (``df``); ``linhas``
    (lista de dicts) só é montada se alguém pedir — em arquivo de milhões de
    linhas, dict por linha custava ~800 MB e segundos à toa, porque a
    esteira consome o DataFrame direto."""
    colunas: list[str]
    metadados: dict = field(default_factory=dict)
    df: object = None
    cabecalho_linha: int = 1
    _linhas: list | None = field(default=None, repr=False)

    @property
    def linhas(self) -> list[dict]:
        if self._linhas is None:
            if self.df is None or not len(self.df):
                self._linhas = []
            else:
                cols = list(self.df.columns)
                self._linhas = [
                    {"linha_origem": int(idx) + self.cabecalho_linha + 1,
                     "dados": dict(zip(cols, row))}
                    for idx, row in zip(
                        self.df.index,
                        self.df.itertuples(index=False, name=None))]
        return self._linhas

    @linhas.setter
    def linhas(self, valor):
        self._linhas = valor


def _hash_arquivo(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for bloco in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _codificacao_forcada(inicio: bytes):
    """BOM manda; sem BOM, o padrão de bytes NUL denuncia UTF-16/32
    (exportação sem BOM virava lixo silencioso cheio de \x00)."""
    if inicio.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if inicio.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    amostra = inicio[:4096]
    if len(amostra) >= 8:
        pares = amostra[0::2]; impares = amostra[1::2]
        nulos_par = pares.count(0) / max(len(pares), 1)
        nulos_impar = impares.count(0) / max(len(impares), 1)
        if nulos_impar > 0.3 and nulos_par < 0.05:
            return "utf-16-le"
        if nulos_par > 0.3 and nulos_impar < 0.05:
            return "utf-16-be"
    return None


def _ler_csv(p: Path, cabecalho_linha: int):
    """Escolhe (codificação, separador) pela leitura mais consistente.

    A escolha é feita numa AMOSTRA (2 mil linhas): arquivo de milhões de
    linhas não é lido 16 vezes para descobrir o separador.
    """
    # Exportação "Unicode" do Excel vem em UTF-16/32 com BOM: sem detectar,
    # o arquivo vira lixo silencioso em cp1252. BOM manda na codificação.
    with p.open("rb") as fh:
        inicio = fh.read(4096)
    forcada = _codificacao_forcada(inicio)
    import csv as _csv
    # separadores presentes no cabeçalho: se a amostra com um deles morre
    # em "EOF inside string", é aspas truncada — não vale trocar de
    # separador e entregar uma coluna só de lixo em silêncio
    cabecalho_txt = ""
    for enc_tentativa in ((forcada,) if forcada else ("utf-8-sig", "cp1252")):
        try:
            with p.open(encoding=enc_tentativa, newline="") as fh:
                linhas_cab = [next(fh, "") for _ in range(cabecalho_linha)]
            cabecalho_txt = linhas_cab[-1] if linhas_cab else ""
            break
        except (UnicodeDecodeError, LookupError):
            continue
    melhor = None  # (pontos, enc, sep)
    for enc in ((forcada,) if forcada else CODIFICACOES):
        for sep in SEPARADORES:
            try:
                import warnings as _warnings
                with _warnings.catch_warnings():
                    _warnings.simplefilter("ignore")
                    cand = pd.read_csv(p, sep=sep, encoding=enc,
                                       header=cabecalho_linha - 1, dtype=object,
                                       nrows=2000, index_col=False)
            except Exception as erro:  # noqa: BLE001 - tenta as demais combinações
                if sep in cabecalho_txt and "EOF inside string" in str(erro):
                    raise ArquivoIlegivel(
                        f"{p.name}: aspas abertas sem fechar (arquivo truncado "
                        "ou corrompido). Reexporte da origem e rode de novo."
                    ) from erro
                continue
            if len(cand.columns) == 0:
                continue
            # Mais colunas e menos células vazias = leitura mais plausível.
            pontos = len(cand.columns) * 1000 - int(cand.isna().sum().sum())
            if melhor is None or pontos > melhor[0]:
                melhor = (pontos, enc, sep)
    if melhor is None:
        raise ArquivoIlegivel(
            f"não consegui ler {p.name}: vazio ou em codificação/separador "
            "que não reconheço. Confira se o arquivo tem cabeçalho e dados.")
    _, enc, sep = melhor
    # Varredura estrita única: aspas truncadas, linha com campo a mais que
    # o cabeçalho (o pandas deslocaria as colunas em silêncio) e a linha
    # FÍSICA de cada registro (quebra dentro de aspas/linha em branco não
    # pode desalinhar a rastreabilidade _linha).
    inicios, contagens = [], []
    try:
        with p.open(encoding=enc, newline="") as fh:
            leitor = _csv.reader(fh, delimiter=sep, strict=True)
            anterior = 0
            for registro in leitor:
                inicios.append(anterior + 1)
                contagens.append(len(registro))
                anterior = leitor.line_num
    except _csv.Error as erro:
        raise ArquivoIlegivel(
            f"{p.name}: aspas abertas sem fechar (arquivo truncado ou "
            f"corrompido: {erro}). Reexporte da origem e rode de novo.") from erro
    except UnicodeDecodeError as erro:
        raise ArquivoIlegivel(
            f"{p.name}: trecho do arquivo não é {enc} válido (linha "
            f"{anterior + 1} em diante). Reexporte da origem em UTF-8.") from erro
    if len(contagens) >= cabecalho_linha:
        campos_cab = contagens[cabecalho_linha - 1]
        for pos in range(cabecalho_linha, len(contagens)):
            if contagens[pos] > campos_cab:
                raise ArquivoIlegivel(
                    f"{p.name}: linha {inicios[pos]} tem {contagens[pos]} campos, "
                    f"mas o cabeçalho tem {campos_cab} (separador '{sep}' sobrando "
                    "ou aspas faltando num texto). Corrija essa linha na origem.")
    df = pd.read_csv(p, sep=sep, encoding=enc,
                     header=cabecalho_linha - 1, dtype=object,
                     index_col=False, skip_blank_lines=False)
    dados = list(range(cabecalho_linha, len(contagens)))
    if len(dados) == len(df):
        df.index = [inicios[pos] - cabecalho_linha - 1 for pos in dados]
        # linha em branco de verdade (registro vazio) não é dado
        df = df[[contagens[pos] > 0 for pos in dados]]
    return df, {"codificacao": enc, "separador": sep}


def _extrair_lista(raw, lista):
    if lista:
        atual = raw
        for parte in str(lista).split("."):
            if not isinstance(atual, dict) or parte not in atual:
                raise ArquivoIlegivel(f"caminho '{lista}' não existe no JSON")
            atual = atual[parte]
        raw = atual
    if isinstance(raw, dict):
        raw = next((v for v in raw.values() if isinstance(v, list)), [raw])
    if not isinstance(raw, list):
        raise ArquivoIlegivel("JSON não contém uma lista de registros")
    if raw and not any(isinstance(r, dict) for r in raw):
        raise ArquivoIlegivel(
            "JSON é uma lista de valores soltos, sem registros com campos "
            "nomeados. Exporte como lista de objetos ({...}, {...}).")
    return raw


def _texto_do_arquivo(p: Path) -> tuple[str, str]:
    """Texto do arquivo: UTF-8 (com ou sem BOM) ou cp1252 (exportação BR).

    JSON/NDJSON de sistema brasileiro antigo vem em cp1252 com acento;
    recusar com erro de codec cru era defeito — o CSV já aceitava.
    """
    dados = p.read_bytes()
    forcada = _codificacao_forcada(dados[:4096])
    for enc in ((forcada,) if forcada else ("utf-8-sig", "cp1252")):
        try:
            return dados.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ArquivoIlegivel(
        f"{p.name}: não reconheci a codificação do texto (nem UTF-8 nem "
        "Windows-1252). Reexporte da origem em UTF-8 e rode de novo.")


def _ler_json(p: Path, lista):
    texto, enc = _texto_do_arquivo(p)
    if p.suffix.lower() in (".jsonl", ".ndjson"):
        registros, numeros = [], []
        for numero, linha in enumerate(texto.splitlines(), start=1):
            if not linha.strip():
                continue
            try:
                registros.append(json.loads(linha))
                numeros.append(numero - 2)  # linha_origem = índice + 2
            except json.JSONDecodeError as erro:
                raise ArquivoIlegivel(
                    f"{p.name}: linha {numero} não é JSON válido ({erro.msg}). "
                    "Corrija essa linha na origem e rode de novo.") from erro
        df = pd.DataFrame(registros)
        if len(df) == len(numeros):
            df.index = numeros
        return df, {"formato_json": "ndjson", "codificacao": enc}
    try:
        raw = json.loads(texto)
    except json.JSONDecodeError as erro:
        raise ArquivoIlegivel(
            f"{p.name}: não é JSON válido (linha {erro.lineno}, coluna "
            f"{erro.colno}: {erro.msg}). Confira se o arquivo foi exportado "
            "inteiro da origem e rode de novo.") from erro
    return pd.DataFrame(_extrair_lista(raw, lista)), {"formato_json": "json",
                                                      "codificacao": enc}


def _detalhe_limpo(erro: Exception, limite: int = 160) -> str:
    """Detalhe técnico curto e imprimível (nunca despeja binário/gigante)."""
    texto = "".join(c if c.isprintable() else "�" for c in str(erro))
    texto = " ".join(texto.split())
    return texto[:limite] + ("…" if len(texto) > limite else "")


def _mensagem_ilegivel(p: Path, ext: str, erro: Exception) -> str:
    """Erro de leitura em linguagem simples, com o detalhe técnico resumido."""
    formato = ext.lstrip(".").upper() or "desconhecido"
    return (f"não consegui ler {p.name}: o arquivo parece corrompido ou não "
            f"é um {formato} válido ({type(erro).__name__}: "
            f"{_detalhe_limpo(erro)}). Confira se a exportação da origem "
            "terminou e se a extensão combina com o conteúdo, e rode de novo.")


def _remover_linhas_total(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    if df.empty or len(df.columns) == 0:
        return df, 0
    primeira = df.iloc[:, 0].astype(object)
    mascara = primeira.map(lambda v: bool(_ROTULO_TOTAL.match(str(v))) if v is not None else False)
    removidas = int(mascara.sum())
    return df[~mascara].reset_index(drop=True), removidas


def ler_planilha(caminho, aba=0, cabecalho_linha=1, remover_linha_total=False,
                 lista=None) -> PlanilhaLida:
    p = Path(caminho)
    if not p.exists():
        raise ArquivoIlegivel(f"arquivo não encontrado: {p}")
    if p.stat().st_size == 0:
        raise ArquivoIlegivel(f"arquivo vazio: {p.name} (0 bytes). "
                              "Confira se a exportação da origem funcionou.")
    ext = p.suffix.lower()
    metadados = {"arquivo": p.name, "formato": ext.lstrip("."),
                 "cabecalho_linha": cabecalho_linha}
    try:
        cabecalho_linha = int(cabecalho_linha)
        if cabecalho_linha < 1:
            raise ArquivoIlegivel("cabecalho_linha precisa ser 1 ou maior")
        metadados["cabecalho_linha"] = cabecalho_linha
        if ext in (".xlsx", ".xlsm", ".xls", ".xltx", ".xltm"):
            df = pd.read_excel(p, sheet_name=aba, header=cabecalho_linha - 1, dtype=object)
            metadados["aba"] = aba
            if ext in (".xlsx", ".xlsm", ".xltx", ".xltm"):
                # Fórmula sem valor calculado (arquivo nunca aberto no Excel)
                # e célula de erro (#DIV/0!) chegam como vazio: contar para
                # o relatório avisar, em vez de o número sumir em silêncio.
                try:
                    from openpyxl import load_workbook
                    wb = load_workbook(p, data_only=False, read_only=True)
                    ws = wb[aba] if isinstance(aba, str) else wb.worksheets[aba]
                    if ws.sheet_state != "visible":
                        metadados["aba_oculta"] = ws.title
                    formulas = erros = 0
                    for linha in ws.iter_rows():
                        for celula in linha:
                            if celula.data_type == "f":
                                formulas += 1
                            elif celula.data_type == "e":
                                erros += 1
                    wb.close()
                    if formulas:
                        metadados["celulas_com_formula"] = formulas
                    if erros:
                        metadados["celulas_com_erro"] = erros
                except Exception:  # noqa: BLE001 - contagem é aviso, não bloqueio
                    pass
        elif ext in (".csv", ".tsv"):
            df, extra = _ler_csv(p, cabecalho_linha)
            metadados.update(extra)
        elif ext == ".parquet":
            df = pd.read_parquet(p)
        elif ext in (".json", ".jsonl", ".ndjson"):
            df, extra = _ler_json(p, lista)
            metadados.update(extra)
        else:
            raise ArquivoIlegivel(f"Extensão não suportada: {ext}")
    except ArquivoIlegivel:
        raise
    except Exception as erro:
        if "Worksheet named" in str(erro) or "not found" in str(erro) and ext.startswith(".xls"):
            raise ArquivoIlegivel(
                f"{p.name}: aba '{aba}' não existe na planilha. Confira o nome "
                "da aba na configuração (aba declarada x aba real do arquivo)."
            ) from erro
        raise ArquivoIlegivel(_mensagem_ilegivel(p, ext, erro)) from erro

    if p.exists():
        metadados["sha256"] = _hash_arquivo(p)
        metadados["tamanho_bytes"] = p.stat().st_size
    if df is None or len(df.columns) == 0:
        return PlanilhaLida(colunas=[], metadados=metadados)

    cols = [
        f"coluna_{i+1}" if (c is None or str(c).startswith("Unnamed:")) else str(c).strip()
        for i, c in enumerate(df.columns)
    ]
    df.columns = cols
    removidas = 0
    if remover_linha_total:
        df, removidas = _remover_linhas_total(df)
    metadados["linhas_total_removidas"] = removidas
    df = df.where(pd.notna(df), None)
    # o pandas renomeia cabeçalho repetido para "valor.1": sinalizar igual,
    # senão a segunda coluna some do radar da configuração em silêncio
    duplicadas = sorted({c for c in cols if cols.count(c) > 1} |
                        {m.group(1) for c in cols
                         if (m := re.match(r"^(.+)\.\d+$", c)) and m.group(1) in cols})
    if duplicadas:
        metadados["colunas_duplicadas"] = duplicadas
    aninhadas = [c for c in cols
                 if any(isinstance(v, (dict, list)) for v in df[c].head(100))]
    if aninhadas:
        metadados["colunas_aninhadas"] = aninhadas
    metadados["linhas_lidas"] = len(df)
    metadados["colunas"] = cols
    return PlanilhaLida(colunas=cols, metadados=metadados, df=df,
                        cabecalho_linha=cabecalho_linha)
