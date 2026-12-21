"""InventÃƒÂ¡rio governado de todas as fontes planilhadas do Bronze.

A descoberta registra evidÃƒÂªncias tÃƒÂ©cnicas. NÃƒÂ£o move arquivos, nÃƒÂ£o escolhe uma
aba como fato e nÃƒÂ£o cria regras de negÃƒÂ³cio.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import unicodedata
from datetime import date, datetime
from itertools import chain
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

VERSAO_DESCOBERTA = 4
EXTENSOES = {".xlsx", ".xlsm", ".xls", ".xltx", ".xltm", ".csv", ".tsv",
             ".parquet", ".json", ".jsonl", ".ndjson", ".zip"}
PALETA = {
    "navy": "#17365D", "blue": "#4472C4", "light": "#D9EAF7",
    "bg": "#F3F6FA", "white": "#FFFFFF", "red": "#C00000",
    "amber": "#E69F00", "green": "#548235", "gray": "#65758B",
}



def _mascarar_cabecalho(valor):
    """Arquivo sem cabeçalho: a 'linha de cabeçalho' é dado pessoal
    (nome/CPF/e-mail) e não pode ir íntegra para cache/Excel."""
    from motor_lake.privacidade import mascarar_texto_livre
    texto = str(valor)
    mascarado = mascarar_texto_livre(texto)
    if mascarado != texto:
        return mascarado
    if "@" in texto or any(c.isdigit() for c in texto):
        return mascarado
    return texto


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloco)
    return h.hexdigest()


_MESES = {
    "jan", "janeiro", "fev", "fevereiro", "mar", "marco", "abr", "abril",
    "mai", "maio", "jun", "junho", "jul", "julho", "ago", "agosto",
    "set", "setembro", "out", "outubro", "nov", "novembro", "dez", "dezembro",
}


def _candidato_de_nome(nome_arquivo, projetos_configurados=()):
    stem = Path(nome_arquivo).stem.casefold()
    tokens = re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii"))
    if not tokens:
        return None, "nome sem identificador utilizavel"
    if len(tokens) >= 3 and tokens[-1] in _MESES and re.fullmatch(r"20\d{2}", tokens[-2]):
        return "_".join(tokens[:-1]), f"prefixo + ano; mes reconhecido: {tokens[-1]}"
    for nome in sorted(projetos_configurados, key=len, reverse=True):
        slug = re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", nome.casefold()).encode("ascii", "ignore").decode("ascii")).strip("_")
        if tokens[:len(slug.split("_"))] == slug.split("_"):
            return nome, "prefixo corresponde a projeto configurado"
    return "_".join(tokens), "nome completo do arquivo"


def _propostas_de_projeto(relatorios, projetos_configurados=()):
    """Agrupa candidatos por evidencias de nome e caminho; nao atribui regra de negocio."""
    grupos = {}
    configurados = {str(x).casefold() for x in projetos_configurados}
    for rel in relatorios:
        candidato, regra = _candidato_de_nome(rel.get("arquivo", rel.get("arquivo_fisico", "")), projetos_configurados)
        partes = Path(rel["localizacao"]).parts
        comparar = "prefixo + ano" in regra or (len(partes) == 1 and regra == "nome completo do arquivo")
        if len(partes) > 1 and partes[0].casefold() != str(candidato).casefold():
            candidato = partes[0]
            regra = "pasta atual do Bronze; confirme a associacao"
            comparar = False
        if not candidato:
            continue
        grupos.setdefault(str(candidato), []).append((rel, regra, comparar))

    propostas = []
    for candidato, itens in sorted(grupos.items()):
        comparar = all(item[2] for item in itens)
        assinaturas = {
            tuple(sorted(tuple(_normalizar_cabecalho(c) for c in aba["cabecalhos_candidatos"])
                         for aba in rel["abas"]))
            for rel, _, _ in itens
        }
        mesma_estrutura = len(assinaturas) <= 1
        for rel, regra, _ in itens:
            if not comparar:
                compatibilidade = "Nao comparada: fontes podem representar tabelas diferentes"
            else:
                compatibilidade = ("Mesmo conjunto de cabecalhos" if mesma_estrutura
                                   else "Cabecalhos diferem; revisar")
            propostas.append({
                "Arquivo": rel["arquivo"],
                "Projeto sugerido": candidato,
                "Evidencia do nome/caminho": regra,
                "Compatibilidade estrutural": compatibilidade,
                "Estado": ("Projeto cadastrado; conferir tabela e cabecalhos" if candidato.casefold() in configurados
                           else "Aguardando confirmacao da regra de negocio"),
                "SHA-256": rel["sha256"],
            })
    return propostas


def _cache_path(controle: Path, rel: dict, localizacao=None) -> Path:
    localizacao = localizacao or rel["localizacao"]
    path_id = hashlib.sha256(localizacao.casefold().encode("utf-8")).hexdigest()[:8]
    stem = Path(rel.get("arquivo_fisico", rel["arquivo"])).stem[:72] or "fonte"
    return controle / "descobertas" / f"{stem}_v{VERSAO_DESCOBERTA}_{path_id}_{rel['sha256'][:12]}.json"


def _organizar_fontes(bronze: Path, controle: Path, relatorios: list, erros: list,
                      projetos_configurados=()) -> list:
    """Move somente fontes soltas que foram integralmente lidas e perfiladas."""
    ledger_path = controle / "duplicatas_sha256.json"
    try:
        duplicatas = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else []
    except (OSError, json.JSONDecodeError):
        duplicatas = []
        erros.append({"arquivo": str(ledger_path), "erro": "O catalogo de duplicatas esta ilegivel; nenhuma copia foi removida."})
        ledger_ok = False
    else:
        ledger_ok = True

    removidos = []
    mantidos_por_hash = {}
    for item in relatorios:
        partes_item = Path(item["localizacao"]).parts
        if len(partes_item) > 1:
            mantidos_por_hash[(partes_item[0].casefold(), item["sha256"])] = item["localizacao"]
    for rel in list(relatorios):
        if len(Path(rel["localizacao"]).parts) != 1:
            continue
        fonte = bronze / rel["localizacao"]
        candidato, _ = _candidato_de_nome(rel.get("arquivo", rel.get("arquivo_fisico", "")), projetos_configurados)
        if not candidato or Path(candidato).name != candidato or candidato in {".", ".."}:
            erros.append({"arquivo": rel["localizacao"], "erro": "Nao foi possivel criar uma pasta segura a partir do nome."})
            continue
        try:
            if _sha256(fonte) != rel["sha256"]:
                raise RuntimeError("o arquivo mudou depois da leitura completa; ele nao foi movido")
            pasta_projeto = bronze / candidato
            pasta_projeto.mkdir(parents=True, exist_ok=True)
            chave_projeto = (candidato.casefold(), rel["sha256"])
            caminho_igual = mantidos_por_hash.get(chave_projeto) if ledger_ok else None
            if caminho_igual is not None:
                mantido = bronze / caminho_igual
                if not mantido.is_file() or _sha256(mantido) != rel["sha256"]:
                    caminho_igual = None
            if caminho_igual is None and ledger_ok:
                for existente in pasta_projeto.rglob("*"):
                    if (existente.is_file() and existente.suffix.lower() in EXTENSOES
                            and not existente.name.startswith(("~$", "."))
                            and existente.stat().st_size == rel["bytes"]):
                        sha_existente = _sha256(existente)
                        mantidos_por_hash[(candidato.casefold(), sha_existente)] = existente.relative_to(bronze).as_posix()
                        if sha_existente == rel["sha256"]:
                            caminho_igual = existente.relative_to(bronze).as_posix()
                            break
            origem = rel["localizacao"]
            cache_antigo = rel.get("_cache_path_origem") or _cache_path(controle, rel, origem)
            if caminho_igual is not None:
                evento = {"arquivo_recebido": origem, "sha256": rel["sha256"],
                          "mantido": caminho_igual}
                if not any(x.get("arquivo_recebido") == origem and x.get("sha256") == rel["sha256"] for x in duplicatas):
                    duplicatas.append(evento)
                    ledger_path.parent.mkdir(parents=True, exist_ok=True)
                    temporario_ledger = ledger_path.with_suffix(".json.tmp")
                    temporario_ledger.write_text(json.dumps(duplicatas, ensure_ascii=False, indent=2), encoding="utf-8")
                    os.replace(temporario_ledger, ledger_path)
                fonte.unlink()
                Path(cache_antigo).unlink(missing_ok=True)
                removidos.append(rel)
                continue
            destino = pasta_projeto / fonte.name
            if destino.exists():
                destino = destino.with_name(f"{destino.stem}__{rel['sha256'][:8]}{destino.suffix}")
            contador = 2
            while destino.exists():  # nunca sobrescreve arquivo alheio
                destino = destino.with_name(
                    f"{fonte.stem}__{rel['sha256'][:8]}_{contador}{fonte.suffix}")
                contador += 1
            os.replace(fonte, destino)
            rel["origem_ingestao"] = rel.get("origem_ingestao", origem)
            rel["arquivo_fisico"] = destino.name
            rel["localizacao"] = destino.relative_to(bronze).as_posix()
            mantidos_por_hash[(candidato.casefold(), rel["sha256"])] = rel["localizacao"]
            rel.pop("_cache_path_origem", None)
            cache_novo = _cache_path(controle, rel)
            cache_novo.parent.mkdir(parents=True, exist_ok=True)
            temporario = cache_novo.with_suffix(".json.tmp")
            temporario.write_text(json.dumps(rel, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            os.replace(temporario, cache_novo)
            Path(cache_antigo).unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - preserva o processamento ap?s uma falha de arquivo
            erros.append({"arquivo": rel["localizacao"], "erro": f"Organizacao interrompida: {type(exc).__name__}: {exc}"})

    for rel in removidos:
        relatorios.remove(rel)
    for rel in relatorios:
        rel.pop("_cache_path_origem", None)
    return duplicatas


def _normalizar_cabecalho(v):
    texto = unicodedata.normalize("NFKD", str(v)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", texto.strip().casefold())


def _raw(valor):
    """Retorna valor de uma célula openpyxl ou valor tabular já lido."""
    return getattr(valor, "value", valor)


def _canon(valor):
    """Converte escalares para representação estável em perfis e hashes de linha."""
    valor = _raw(valor)
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return ""
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, (datetime, date)):
        return valor.isoformat()
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor)


def _tipo(v):
    v = _raw(v)
    if v is None or (isinstance(v, float) and pd.isna(v)) or _canon(v) == "":
        return "vazio"
    if isinstance(v, str) and not v.strip():
        return "vazio"
    if isinstance(v, bool):
        return "booleano"
    if isinstance(v, (datetime, date)):
        return "data"
    if isinstance(v, (int, float)):
        return "numero"
    if isinstance(v, str):
        texto = v.strip()
        if re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", texto):
            return "numero_aparente"
        if re.fullmatch(r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}(?:[ T].*)?", texto):
            return "data_aparente"
    return "texto"


def _header_candidate(rows, limite=50):
    """Retorna apenas uma linha candidata; nunca a trata como regra confirmada."""
    melhor = None
    for n, row in enumerate(rows, start=1):
        if n > limite:
            break
        vals = [_canon(v) for v in row]
        ocupadas = [v for v in vals if v.strip()]
        if len(ocupadas) < 1:
            continue
        texto = sum(not _tipo(v) in {"numero", "booleano", "data"} for v in row if v is not None)
        distintos = len({v.casefold() for v in ocupadas})
        pontuacao = (len(ocupadas), texto, distintos, -n)
        if melhor is None or pontuacao > melhor[0]:
            melhor = (pontuacao, n, vals)
    return (melhor[1], melhor[2]) if melhor else (None, [])


def _perfil_linhas(nome_aba, rows, estado="nÃƒÂ£o informado", caminho=""):
    iterator = iter(rows)
    amostra = []
    for _ in range(50):
        try:
            amostra.append(next(iterator))
        except StopIteration:
            break
    header_idx, headers = _header_candidate(amostra)
    largura = max([len(r) for r in amostra] + [len(headers), 0])
    headers = (headers + [""] * largura)[:largura]
    nomes_norm = [_normalizar_cabecalho(h) for h in headers]
    cols = [{"indice": i + 1,
             "cabecalho_candidato": _mascarar_cabecalho(h) if h else f"coluna_{i+1}",
             "cabecalho_vazio": not bool(h.strip()),
             "cabecalho_duplicado": bool(h.strip()) and nomes_norm.count(_normalizar_cabecalho(h)) > 1,
             "vazios": 0, "tipos_observados": {}, "distintos_exatos": 0}
            for i, h in enumerate(headers)]
    total_linhas = linhas_de_dados = linhas_vazias = formulas = erros_formula = 0
    linhas_nao_vazias = 0
    with tempfile.TemporaryDirectory(prefix="dados_plataforma_perfil_") as tmp:
        db = sqlite3.connect(Path(tmp) / "perfil.sqlite3")
        db.execute("CREATE TABLE linhas (digest TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE distintos (coluna INTEGER, digest TEXT, UNIQUE(coluna, digest))")
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA cache_size=-64000")
        lote_linhas, lote_distintos = [], []
        for numero_linha, row in enumerate(chain(amostra, iterator), start=1):
            total_linhas += 1
            if len(row) > largura:
                for i in range(largura, len(row)):
                    cols.append({"indice": i + 1, "cabecalho_candidato": f"coluna_{i+1}",
                                 "cabecalho_vazio": True, "cabecalho_duplicado": False,
                                 "vazios": 0, "tipos_observados": {}, "distintos_exatos": 0})
                largura = len(row)
            vals = list(row) + [None] * (largura - len(row))
            if not any(_tipo(v) != "vazio" for v in vals):
                linhas_vazias += 1
            eh_dado = header_idx is not None and numero_linha > header_idx
            if eh_dado:
                linhas_de_dados += 1
                if any(_tipo(v) != "vazio" for v in vals):
                    linhas_nao_vazias += 1
                    canon_tipado = [[_tipo(v), "" if _tipo(v) == "vazio" else _canon(v)] for v in vals]
                    hrow = hashlib.sha256(json.dumps(canon_tipado, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
                    lote_linhas.append((hrow,))
                    if len(lote_linhas) >= 5000:
                        db.executemany("INSERT OR IGNORE INTO linhas VALUES (?)", lote_linhas)
                        lote_linhas.clear()
            for i, v in enumerate(vals):
                if getattr(v, "data_type", None) == "f":
                    formulas += 1
                elif getattr(v, "data_type", None) == "e":
                    erros_formula += 1
                if not eh_dado:
                    continue
                tipo = _tipo(v)
                cols[i]["tipos_observados"][tipo] = cols[i]["tipos_observados"].get(tipo, 0) + 1
                if tipo == "vazio":
                    cols[i]["vazios"] += 1
                else:
                    valor = hashlib.sha256(json.dumps([tipo, _canon(v)], ensure_ascii=False).encode("utf-8")).hexdigest()
                    lote_distintos.append((i, valor))
                    if len(lote_distintos) >= 50000:
                        db.executemany("INSERT OR IGNORE INTO distintos VALUES (?, ?)", lote_distintos)
                        lote_distintos.clear()
        if lote_linhas:
            db.executemany("INSERT OR IGNORE INTO linhas VALUES (?)", lote_linhas)
        if lote_distintos:
            db.executemany("INSERT OR IGNORE INTO distintos VALUES (?, ?)", lote_distintos)
        db.commit()
        duplicadas = linhas_nao_vazias - db.execute("SELECT COUNT(*) FROM linhas").fetchone()[0]
        for i, col in enumerate(cols):
            col["distintos_exatos"] = db.execute("SELECT COUNT(*) FROM distintos WHERE coluna=?", (i,)).fetchone()[0]
            col["mistura_de_tipos"] = sum(1 for t, n in col["tipos_observados"].items() if t != "vazio" and n > 0) > 1
            col["vazia_em_todas_linhas"] = linhas_de_dados > 0 and col["vazios"] == linhas_de_dados
        db.close()
    return {
        "aba": str(nome_aba), "estado": estado, "linhas_fisicas_lidas": total_linhas,
        "linhas_de_dados_apos_cabecalho_candidato": linhas_de_dados,
        "linha_cabecalho_candidata": header_idx,
        "cabecalhos_candidatos": [_mascarar_cabecalho(h) for h in headers],
        "colunas": cols, "linhas_vazias": linhas_vazias,
        "linhas_duplicadas_exatas": duplicadas, "formulas": formulas, "erros_formula": erros_formula,
        "resultado_calculado_formulas_verificado": False,
        "revisao_humana": True,
    }


def _perfil_excel(path: Path):
    if path.suffix.lower() == ".xls":
        import xlrd
        livro = xlrd.open_workbook(str(path), on_demand=True)
        perfis = []
        try:
            for indice in range(livro.nsheets):
                aba = livro.sheet_by_index(indice)
                linhas = (aba.row_values(i) for i in range(aba.nrows))
                perfil = _perfil_linhas(aba.name, linhas, "n\u00e3o informado", str(path))
                perfil["formulas_verificadas"] = False
                perfil["metadados_excel_verificados"] = False
                perfil["tabelas_excel"] = None
                perfil["validacoes_excel"] = None
                perfis.append(perfil)
        finally:
            livro.release_resources()
        return perfis
    wb = load_workbook(path, read_only=True, data_only=False)
    resultado = []
    try:
        for ws in wb.worksheets:
            perfil = _perfil_linhas(ws.title, ws.iter_rows(values_only=False), ws.sheet_state, str(path))
            perfil["dimensao_declarada"] = {"linhas": ws.max_row, "colunas": ws.max_column}
            perfil["formulas_verificadas"] = True
            perfil["metadados_excel_verificados"] = False
            # ReadOnlyWorksheet does not expose tables or data validations. Null means unknown, not zero.
            perfil["validacoes_excel"] = None
            perfil["tabelas_excel"] = None
            perfil["revisao_humana"] = True
            resultado.append(perfil)
    finally:
        wb.close()
    return resultado


def _perfil_tabular(path: Path):
    ext = path.suffix.lower()
    if ext in (".csv", ".tsv"):
        separador = "\t" if ext == ".tsv" else None
        try:
            blocos = pd.read_csv(path, sep=separador, engine="python",
                                 dtype=object, chunksize=50_000)
            primeiro = next(blocos, None)
        except UnicodeDecodeError:
            # Dado aberto federal costuma vir em Latin-1/cp1252 (ex.: CVM):
            # a descoberta não pode bloquear todos os projetos por encoding.
            blocos = pd.read_csv(path, sep=separador, engine="python",
                                 dtype=object, chunksize=50_000,
                                 encoding="cp1252")
            primeiro = next(blocos, None)
        if primeiro is None:
            return [_perfil_linhas("dados", (), "n\u00e3o aplic\u00e1vel")]
        cabecalhos = [str(c) for c in primeiro.columns]
        def linhas_csv():
            yield from primeiro.itertuples(index=False, name=None)
            for bloco in blocos:
                yield from bloco.itertuples(index=False, name=None)
        return [_perfil_linhas("dados", chain((cabecalhos,), linhas_csv()), "n\u00e3o aplic\u00e1vel")]
    if ext == ".parquet":
        import pyarrow.parquet as pq
        arquivo = pq.ParquetFile(path)
        cabecalhos = list(arquivo.schema.names)
        def linhas_parquet():
            for batch in arquivo.iter_batches(batch_size=50_000):
                yield from batch.to_pylist()
        linhas = chain((cabecalhos,), (tuple(l.get(c) for c in cabecalhos) for l in linhas_parquet()))
        return [_perfil_linhas("dados", linhas, "n\u00e3o aplic\u00e1vel")]
    if ext in (".json", ".jsonl", ".ndjson"):
        dados = path.read_bytes()
        for enc in ("utf-8-sig", "cp1252"):
            try:
                texto = dados.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("JSON em codificação não reconhecida (nem UTF-8 nem cp1252)")
        if ext == ".json":
            from ingestao.leitor import _extrair_lista
            registros = _extrair_lista(json.loads(texto), None)
        else:
            registros = [json.loads(linha) for linha in texto.splitlines()
                         if linha.strip()]
        return _perfilar_dataframe(pd.json_normalize(registros))
    raise ValueError(f"Formato tabular n\u00e3o suportado: {ext}")


def _perfilar_dataframe(df):
    cabecalhos = [str(c) for c in df.columns]
    linhas = chain((cabecalhos,), df.itertuples(index=False, name=None))
    return [_perfil_linhas("dados", linhas, "n\u00e3o aplic\u00e1vel")]

def _linha_resumo(rel):
    abas = rel["abas"]
    linhas = sum(a["linhas_fisicas_lidas"] for a in abas)
    linhas_dados = sum(a.get("linhas_de_dados_apos_cabecalho_candidato", 0) for a in abas)
    colunas = sum(len(a["colunas"]) for a in abas)
    duplicadas = sum(a["linhas_duplicadas_exatas"] for a in abas)
    vazias = sum(a["linhas_vazias"] for a in abas)
    misturas = sum(c["mistura_de_tipos"] for a in abas for c in a["colunas"])
    return {"Arquivo": rel["arquivo"], "Localização": rel["localizacao"], "Abas lidas": len(abas),
            "Linhas percorridas": linhas, "Linhas ap\u00f3s cabe\u00e7alho candidato": linhas_dados, "Colunas verificadas": colunas,
            "Duplicatas exatas": duplicadas, "Linhas vazias": vazias,
            "Colunas com tipos mistos": misturas, "SHA-256": rel["sha256"]}


def _gerar_excel(relatorios, destino: Path, erros_leitura=None, propostas=None, duplicatas=None):
    erros_leitura = erros_leitura or []
    propostas = propostas or []
    duplicatas = duplicatas or []
    arquivos = pd.DataFrame([_linha_resumo(r) for r in relatorios])
    abas = pd.DataFrame([
        {"Arquivo": r["arquivo"], "Aba": a["aba"], "Estado": a["estado"],
         "Linhas percorridas": a["linhas_fisicas_lidas"],
         "Linhas ap\u00f3s cabe\u00e7alho candidato": a.get("linhas_de_dados_apos_cabecalho_candidato", 0),
         "Linha candidata a cabe\u00e7alho": a["linha_cabecalho_candidata"],
         "Duplicatas exatas": a["linhas_duplicadas_exatas"], "Linhas vazias": a["linhas_vazias"],
         "F\u00f3rmulas": a["formulas"], "C\u00e9lulas marcadas com erro": a.get("erros_formula", 0),
         "Resultados calculados das f\u00f3rmulas verificados": "N\u00e3o",
         "Tabelas Excel": a.get("tabelas_excel", 0), "Valida\u00e7\u00f5es Excel": a.get("validacoes_excel", 0)}
        for r in relatorios for a in r["abas"]
    ])
    colunas = pd.DataFrame([
        {"Arquivo": r["arquivo"], "Aba": a["aba"], "Posi\u00e7\u00e3o": c["indice"],
         "Cabe\u00e7alho candidato": c["cabecalho_candidato"], "Vazios": c["vazios"],
         "Valores distintos": c["distintos_exatos"],
         "Tipos observados": ", ".join(f"{k}: {v}" for k, v in c["tipos_observados"].items()),
         "Mistura de tipos": "Revisar" if c["mistura_de_tipos"] else "N\u00e3o observada",
         "Cabe\u00e7alho vazio": "Revisar" if c.get("cabecalho_vazio") else "N\u00e3o",
         "Cabe\u00e7alho repetido": "Revisar" if c.get("cabecalho_duplicado") else "N\u00e3o",
         "Coluna totalmente vazia": "Revisar" if c.get("vazia_em_todas_linhas") else "N\u00e3o"}
        for r in relatorios for a in r["abas"] for c in a["colunas"]
    ])
    problemas = []
    for r in relatorios:
        for a in r["abas"]:
            def anotar(achado, qtd, explicacao, arquivo=r["arquivo"], aba=a["aba"]):
                problemas.append({"Arquivo": arquivo, "Aba": aba, "Achado": achado,
                                  "Quantidade": qtd, "Explica\u00e7\u00e3o": explicacao})
            if a["linhas_duplicadas_exatas"]:
                anotar("Linhas repetidas exatamente", a["linhas_duplicadas_exatas"],
                       "Foram contadas como iguais dentro desta aba. Nenhuma linha foi removida.")
            if a["linhas_vazias"]:
                anotar("Linhas totalmente vazias", a["linhas_vazias"],
                       "N\u00e3o cont\u00eam valores. Foram registradas, sem altera\u00e7\u00e3o na origem.")
            if a.get("erros_formula", 0):
                anotar("C\u00e9lulas armazenadas com erro", a["erros_formula"],
                       "A c\u00e9lula foi armazenada como erro. Resultados calculados de f\u00f3rmulas n\u00e3o s\u00e3o recalculados nesta leitura.")
            if a["estado"] in {"hidden", "veryHidden"}:
                anotar("Aba oculta", 1, "A aba foi lida. Confirme se ela deve entrar na an\u00e1lise de neg\u00f3cio.")
            for c in a["colunas"]:
                if c.get("cabecalho_vazio"):
                    anotar(f"Sem cabe\u00e7alho identificado na coluna {c['indice']}", 1,
                           "A linha candidata n\u00e3o trouxe um nome para esta coluna.")
                if c.get("cabecalho_duplicado"):
                    anotar(f"Cabe\u00e7alho repetido: {c['cabecalho_candidato']}", 1,
                           "Cabe\u00e7alhos iguais podem causar colis\u00e3o ao importar. Confirme antes de renomear.")
                if c.get("vazia_em_todas_linhas"):
                    anotar(f"Coluna sem valores: {c['cabecalho_candidato']}",
                           a.get("linhas_de_dados_apos_cabecalho_candidato", 0),
                           "Nenhum valor foi observado depois da linha candidata a cabe\u00e7alho.")
                if c["mistura_de_tipos"]:
                    tipos = ", ".join(t for t in c["tipos_observados"] if t != "vazio")
                    anotar(f"Tipos diferentes na coluna candidata {c['cabecalho_candidato']}", len(c["tipos_observados"]),
                           f"Tipos t\u00e9cnicos observados: {tipos}. O significado e a a\u00e7\u00e3o precisam de confirma\u00e7\u00e3o.")
    df_prob = pd.DataFrame(problemas)
    df_erros = pd.DataFrame([{"Arquivo": e["arquivo"], "Falha": e["erro"],
                              "Pr\u00f3ximo passo": "Confira a integridade do arquivo e se o formato \u00e9 compat\u00edvel."}
                             for e in erros_leitura])
    df_propostas = pd.DataFrame(propostas)
    df_duplicatas = pd.DataFrame(duplicatas)
    totais = {
        "Fontes mantidas no inventario": len(relatorios),
        "Abas lidas": sum(len(r["abas"]) for r in relatorios),
        "Linhas percorridas": sum(a["Linhas percorridas"] for a in abas.to_dict("records")) if len(abas) else 0,
        "Linhas ap\u00f3s cabe\u00e7alho candidato": sum(a.get("linhas_de_dados_apos_cabecalho_candidato", 0) for r in relatorios for a in r["abas"]),
        "Colunas verificadas": sum(len(a["colunas"]) for r in relatorios for a in r["abas"]),
        "Duplicatas exatas": sum(a["linhas_duplicadas_exatas"] for r in relatorios for a in r["abas"]),
        "Inconsist\u00eancias apontadas": len(problemas),
        "Falhas de leitura": len(erros_leitura),
        "Arquivos com projeto sugerido": len(propostas),
        "Duplicatas confirmadas no catalogo": len(duplicatas),
    }
    format_titulo = {"bold": True, "font_size": 18, "font_color": "#FFFFFF", "bg_color": PALETA["navy"], "valign": "vcenter"}
    format_sub = {"font_color": PALETA["gray"], "text_wrap": True, "valign": "vcenter"}
    format_header = {"bold": True, "font_color": "#FFFFFF", "bg_color": PALETA["blue"], "text_wrap": True, "valign": "vcenter"}
    with pd.ExcelWriter(destino, engine="xlsxwriter", engine_kwargs={"options": {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True}}) as writer:
        arquivos.to_excel(writer, sheet_name="Arquivos", index=False)
        abas.to_excel(writer, sheet_name="Abas", index=False)
        colunas.to_excel(writer, sheet_name="Colunas", index=False)
        df_propostas.to_excel(writer, sheet_name="Propostas", index=False)
        df_duplicatas.to_excel(writer, sheet_name="Duplicatas SHA-256", index=False)
        df_prob.to_excel(writer, sheet_name="Inconsist\u00eancias", index=False)
        df_erros.to_excel(writer, sheet_name="Erros de leitura", index=False)
        wb = writer.book
        wb.set_properties({"title": "Descoberta e inconsist\u00eancias", "subject": "Governan\u00e7a de dados",
                           "author": "Plataforma de Dados", "comments": "Evid\u00eancias t\u00e9cnicas; regras de neg\u00f3cio aguardam confirma\u00e7\u00e3o."})
        ws = wb.add_worksheet("Resumo")
        ws.hide_gridlines(2)
        ws.set_column("A:H", 20)
        ws.set_row(0, 36)
        ws.merge_range("A1:H1", "RELAT\u00d3RIO DE DESCOBERTA E ERROS", wb.add_format(format_titulo))
        ws.merge_range("A2:H3", "Todas as abas e linhas foram percorridas. O relat\u00f3rio descreve achados t\u00e9cnicos; n\u00e3o aprova regras de neg\u00f3cio nem altera as fontes. Resultados calculados de f\u00f3rmulas e metadados de valida\u00e7\u00e3o n\u00e3o foram verificados.", wb.add_format(format_sub))
        card_label = wb.add_format({"bold": True, "font_color": PALETA["navy"], "bg_color": PALETA["light"], "align": "center", "valign": "vcenter", "text_wrap": True})
        card_value = wb.add_format({"bold": True, "font_size": 20, "font_color": PALETA["navy"], "bg_color": "#FFFFFF", "align": "center", "valign": "vcenter", "bottom": 2, "bottom_color": PALETA["blue"]})
        for i, (label, value) in enumerate(totais.items()):
            row, col = 5 + (i // 4) * 3, (i % 4) * 2
            ws.merge_range(row, col, row, col + 1, label, card_label)
            ws.merge_range(row + 1, col, row + 1, col + 1, value, card_value)
        linha_nota = 5 + 3 * ((len(totais) + 3) // 4)
        ws.merge_range(linha_nota, 0, linha_nota + 1, 7,
                       "Linhas duplicadas sao contadas dentro da aba e nao alteradas. Arquivos soltos foram organizados; copias identicas removidas aparecem na aba Duplicatas SHA-256.",
                       wb.add_format(format_sub))
        ws.activate()
        ws.set_first_sheet()
        ws.set_tab_color(PALETA["navy"])
        fmt_coluna = wb.add_format(format_header)
        for nome in ("Arquivos", "Abas", "Colunas", "Propostas", "Duplicatas SHA-256", "Inconsist\u00eancias", "Erros de leitura"):
            sh = writer.sheets[nome]
            sh.hide_gridlines(2)
            sh.freeze_panes(1, 0)
            sh.set_tab_color(PALETA["red"] if nome in {"Inconsist\u00eancias", "Erros de leitura"} else PALETA["blue"])
            df = {"Arquivos": arquivos, "Abas": abas, "Colunas": colunas, "Propostas": df_propostas, "Duplicatas SHA-256": df_duplicatas,
                  "Inconsist\u00eancias": df_prob, "Erros de leitura": df_erros}[nome]
            if len(df.columns):
                sh.autofilter(0, 0, max(len(df), 1), len(df.columns) - 1)
            sh.set_row(0, 30)
            for idx, col in enumerate(df.columns):
                sh.write(0, idx, col, fmt_coluna)
                formato_coluna = wb.add_format({"num_format": "#,##0"}) if pd.api.types.is_numeric_dtype(df[col]) else None
                sh.set_column(idx, idx, min(max(len(str(col)) + 2, 16), 52), formato_coluna)
        for sheet in ("Duplicatas SHA-256", "Inconsist\u00eancias", "Erros de leitura"):
            sh = writer.sheets[sheet]
            sh.conditional_format(1, 0, max(len(df_prob), len(df_erros), 1), 0,
                                  {"type": "no_blanks", "format": wb.add_format({"font_color": PALETA["red"], "bg_color": "#FCE4D6"})})

def descobrir(pasta_bronze: Path, pasta_controle: Path, projetos_configurados=(),
              escopo=None) -> dict:
    # escopo=<projeto>: só a pasta dele (+ fontes soltas na raiz, que
    # podem ser dele). Rodar um projeto redescobria o bronze inteiro de
    # todos os projetos a cada rodada (custo medido na certificação).
    def _no_escopo(path):
        if not escopo:
            return True
        partes = path.relative_to(bronze).parts
        return len(partes) == 1 or partes[0] == escopo
    bronze = Path(pasta_bronze).resolve()
    controle = Path(pasta_controle).resolve()
    if not bronze.is_dir():
        raise FileNotFoundError(
            f"pasta de entrada não encontrada: {bronze} — confira o "
            "caminho; descoberta em pasta errada não é 'nada a fazer'")
    arquivos_no_bronze = sorted(
        p for p in bronze.rglob("*") if p.is_file() and _no_escopo(p)
        and p.resolve().is_relative_to(bronze)
        and not p.name.startswith(("~$", "."))
        and p.name.lower() != "_leia_me.txt"
        and not p.name.endswith((".sugerido", ".override.yaml", ".gitkeep", ".tmp", ".part", ".crdownload"))
        and not any(part.startswith("_") for part in p.relative_to(bronze).parts[:-1])
    )
    fontes = [p for p in arquivos_no_bronze if p.suffix.lower() in EXTENSOES]
    nao_suportados = [
        {"arquivo": p.relative_to(bronze).as_posix(),
         "erro": f"Formato {p.suffix or '(sem extensao)'} nao suportado pela descoberta; a fonte nao foi ignorada."}
        for p in arquivos_no_bronze if p.suffix.lower() not in EXTENSOES
    ]
    relatorios = []
    erros = list(nao_suportados)
    for path in fontes:
        try:
            digest = _sha256(path)
            path_id = hashlib.sha256(path.relative_to(bronze).as_posix().casefold().encode("utf-8")).hexdigest()[:8]
            stem = path.stem[:72] or "fonte"
            rel_path = controle / "descobertas" / f"{stem}_v{VERSAO_DESCOBERTA}_{path_id}_{digest[:12]}.json"
            if rel_path.exists():
                cache = json.loads(rel_path.read_text(encoding="utf-8"))
                if (isinstance(cache, dict)
                        and cache.get("versao_descoberta") == VERSAO_DESCOBERTA
                        and cache.get("sha256") == digest
                        and cache.get("localizacao")
                        == path.relative_to(bronze).as_posix()
                        and isinstance(cache.get("abas"), list)
                        and all(isinstance(a, dict)
                                and "cabecalhos_candidatos" in a
                                and "colunas" in a
                                for a in cache["abas"])):
                    cache["_cache_path_origem"] = str(rel_path)
                    relatorios.append(cache)
                    continue
            extra_zip = {}
            if path.suffix.lower() == ".zip":
                from ingestao.leitor import membro_zip_temporario
                with membro_zip_temporario(path) as (membro, extra_zip):
                    abas = _perfil_excel(membro) if membro.suffix.lower() in {
                        ".xlsx", ".xlsm", ".xls", ".xltx", ".xltm"} \
                        else _perfil_tabular(membro)
            else:
                abas = _perfil_excel(path) if path.suffix.lower() in {".xlsx", ".xlsm", ".xls", ".xltx", ".xltm"} else _perfil_tabular(path)
            if _sha256(path) != digest:
                raise RuntimeError("o arquivo mudou durante a descoberta; tente novamente com a fonte fechada")
            rel = {"versao_descoberta": VERSAO_DESCOBERTA,
                   "arquivo": path.name, "localizacao": path.relative_to(bronze).as_posix(),
                   "sha256": digest, "bytes": path.stat().st_size,
                   "descoberto_em": datetime.now().astimezone().isoformat(),
                   "abas": abas, "regras_negocio": "n\u00e3o inferidas; aguardam confirma\u00e7\u00e3o",
                   **extra_zip}
            relatorios.append(rel)
            rel_path.parent.mkdir(parents=True, exist_ok=True)
            temp = rel_path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(rel, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            os.replace(temp, rel_path)
            rel["_cache_path_origem"] = str(rel_path)
        except Exception as exc:  # noqa: BLE001 - registra erro isolado e continua o lote
            erros.append({"arquivo": str(path.relative_to(bronze)), "erro": f"{type(exc).__name__}: {exc}"})
    duplicatas = _organizar_fontes(bronze, controle, relatorios, erros, projetos_configurados)
    propostas = _propostas_de_projeto(relatorios, projetos_configurados)
    if relatorios or erros or duplicatas:
        digest_exec = hashlib.sha256((str(VERSAO_DESCOBERTA) + "".join(r["localizacao"] + r["sha256"] for r in relatorios) + json.dumps(erros, sort_keys=True) + json.dumps(propostas, sort_keys=True, ensure_ascii=False) + json.dumps(duplicatas, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()[:12]
        destino = controle / "descobertas" / f"Erros_{digest_exec}.xlsx"
        destino.parent.mkdir(parents=True, exist_ok=True)
        if not destino.exists():
            temporario = destino.with_name(f".{destino.stem}.tmp.xlsx")
            try:
                _gerar_excel(relatorios, temporario, erros, propostas, duplicatas)
                os.replace(temporario, destino)
            finally:
                temporario.unlink(missing_ok=True)
    else:
        destino = None
    arquivos_finais = [p for p in bronze.rglob("*") if p.is_file()
                       and _no_escopo(p)
                       and not p.name.startswith(("~$", ".")) and p.name.lower() != "_leia_me.txt"
                       and not p.name.endswith((".sugerido", ".override.yaml", ".gitkeep", ".tmp", ".part", ".crdownload"))
                       and not any(part.startswith("_") for part in p.relative_to(bronze).parts[:-1])]
    return {"arquivos": len(arquivos_finais), "escopo": escopo, "relatorios": relatorios, "erros_leitura": erros,
            "propostas": propostas, "duplicatas_sha256": duplicatas, "relatorio_excel": destino}


