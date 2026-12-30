"""Fundação de plataforma (roadmap P0/P1) — reutilizável para qualquer projeto.

Princípio-mãe: projeto novo nasce de manifesto confirmado + contrato +
conector certificado + template, nunca de código novo no motor. Regra de
negócio mora em configuração versionada; sem os 5 portões de entendimento
o sistema só pergunta, não adivinha. Divergência reprova nomeando.

P0: ambientes selados (sintético nunca mistura com produção), segurança de
base (varredura de segredo, RBAC por projeto), backup/restauração provados
por hash. P1: manifesto versionado (semver), SDK/certificação de conector,
template dourado e pacotes de domínio como configuração. P2 (contrato):
retry só idempotente e chave de idempotência de execução.

Limites honestos: RBAC aqui é a regra pura testável (quem decide acesso);
autenticação, cofre e RLS/OLS reais vivem no ambiente de execução. CI com
PostgreSQL real depende de colar o workflow na web do GitHub (o app não
tem permissão ``workflows``) — proposta em docs/ci_postgres_real.md.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import zipfile
from pathlib import Path

AMBIENTES = ("dev", "homologacao", "producao")
ACOES = ("ler", "executar", "promover", "administrar")
PAPEIS = {  # papel -> ações permitidas (menor privilégio)
    "leitor": {"ler"},
    "operador": {"ler", "executar"},
    "aprovador": {"ler", "executar", "promover"},
    "admin": set(ACOES),
}
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_SEGREDO = [
    ("chave privada", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("token AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token GitHub", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("senha em URL", re.compile(r"://[^/\s:@]+:[^/\s:@]+@")),
    ("atribuicao de segredo", re.compile(
        r"(?i)\b(?:senha|password|secret|token|api[_-]?key)\s*[:=]\s*['\"][^'\"]{8,}['\"]")),
]
# Placeholder aceito é só marcador inequívoco (<SENHA_NO_ENV>, ${VAR},
# {{ secrets.X }}, ***). A palavra "senha"/"exemplo" num valor NÃO isenta:
# segredo nenhum mora em código/arquivo, nem de mentira — mora no .env.
_PLACEHOLDER = re.compile(r"<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|\*\*\*")


class PlataformaErro(ValueError):
    """Reprovação nomeada: a mensagem diz o quê e onde."""


# --- P1: manifesto de projeto versionado + 5 portões -----------------------
OBRIGATORIOS = ("empresa", "nicho", "personas", "perguntas", "fontes",
                "grao", "chaves", "regras", "identidade", "sigilo")


def validar_manifesto(m: dict) -> list[str]:
    """Retorna perguntas/erros nomeados; lista vazia = manifesto válido."""
    erros: list[str] = []
    if not isinstance(m, dict):
        return ["manifesto: precisa ser um objeto (dict)"]
    versao = str(m.get("versao_manifesto", ""))
    if not _SEMVER.match(versao):
        erros.append(f"versao_manifesto: '{versao}' não é semver (ex.: 1.0.0)")
    for campo in OBRIGATORIOS:
        if not m.get(campo):
            erros.append(f"{campo}: faltante — pergunta ao dono do projeto, não adivinhar")
    # 5 portões de entendimento
    if m.get("nicho") and not m.get("nicho_confirmado"):
        erros.append("portão 1: nicho declarado mas não confirmado")
    if m.get("personas") and not m.get("decisoes"):
        erros.append("portão 2: personas sem decisões declaradas")
    if m.get("regras") and not isinstance(m["regras"], (list, dict)):
        erros.append("portão 3: regras precisam ser lista/dict declarativo")
    if m.get("fontes") and not m.get("inventario"):
        erros.append("portão 4: fontes sem inventário de tabelas/colunas")
    if not m.get("confirmado"):
        erros.append("portão 5: falta confirmação explícita (confirmado: true)")
    if m.get("sigilo") not in (None, "publico", "interno", "confidencial", "sensivel"):
        erros.append(f"sigilo: '{m.get('sigilo')}' fora de publico/interno/confidencial/sensivel")
    return erros


def exigir_manifesto_valido(m: dict) -> dict:
    erros = validar_manifesto(m)
    if erros:
        raise PlataformaErro("manifesto reprovado: " + "; ".join(erros))
    return m


# --- P0: ambientes selados --------------------------------------------------
def validar_ambiente(ambiente: str, origem_dado: str) -> None:
    if ambiente not in AMBIENTES:
        raise PlataformaErro(f"ambiente '{ambiente}' fora de {AMBIENTES}")
    if ambiente == "producao" and origem_dado == "sintetico":
        raise PlataformaErro("ambiente selado: dado sintético nunca entra em produção")
    if ambiente != "producao" and origem_dado == "producao_real":
        raise PlataformaErro("ambiente selado: dado real de produção não desce para dev/homologação")


def promover(de: str, para: str, aprovado_por: str | None) -> dict:
    ordem = {a: i for i, a in enumerate(AMBIENTES)}
    if de not in ordem or para not in ordem or ordem[para] != ordem[de] + 1:
        raise PlataformaErro(f"promoção inválida: {de} -> {para} (um passo por vez)")
    if not aprovado_por:
        raise PlataformaErro("promoção exige aprovação nomeada (quem aprovou)")
    return {"de": de, "para": para, "aprovado_por": aprovado_por}


# --- P0: RBAC por projeto + varredura de segredo ----------------------------
def pode(acessos: dict, usuario: str, projeto: str, acao: str) -> bool:
    """acessos: {projeto: {usuario: papel}}. Sem papel = negado (testado)."""
    if acao not in ACOES:
        raise PlataformaErro(f"ação '{acao}' fora de {ACOES}")
    papel = (acessos.get(projeto) or {}).get(usuario)
    return acao in PAPEIS.get(papel, set())


def varrer_segredos(texto: str, origem: str = "texto") -> list[str]:
    achados = []
    for nome, rx in _SEGREDO:
        for m in rx.finditer(texto):
            trecho = m.group(0)
            if _PLACEHOLDER.search(trecho):
                continue
            achados.append(f"{origem}: possível {nome} (trecho mascarado)")
    return achados


def varrer_arquivos(raiz: str | Path, extensoes=(
        ".py", ".md", ".yaml", ".yml", ".json", ".toml", ".txt", ".cfg",
        ".ini", ".example")) -> list[str]:
    raiz = Path(raiz)
    achados: list[str] = []
    for p in sorted(raiz.rglob("*")):
        if (p.is_file() and p.suffix in extensoes
                and ".git" not in p.parts and "__pycache__" not in p.parts
                and "vendor" not in p.parts):  # biblioteca de terceiro minificada
            achados += varrer_segredos(p.read_text(encoding="utf-8", errors="ignore"), str(p))
    return achados


class LimitadorTaxa:
    """Rate limit de janela fixa por chave (IP/token), thread-safe.

    Defesa em profundidade contra abuso/força bruta na API local: estourou
    o teto, responde 429 com Retry-After. Não é garantia absoluta contra
    invasão — rede fechada, token no .env e menor privilégio completam.
    """

    def __init__(self, limite: int = 60, janela_segundos: float = 60.0):
        if not isinstance(limite, int) or isinstance(limite, bool) or limite < 1:
            raise PlataformaErro(f"rate limit: limite inválido {limite!r} (inteiro >= 1)")
        if janela_segundos <= 0:
            raise PlataformaErro("rate limit: janela precisa ser positiva")
        self.limite = limite
        self.janela = float(janela_segundos)
        self._contagem: dict[str, tuple[float, int]] = {}
        self._trava = threading.Lock()

    def permitir(self, chave: str, agora: float | None = None) -> tuple[bool, int]:
        """(permitido, retry_after_segundos). Chave nunca é o segredo cru."""
        agora = time.monotonic() if agora is None else agora
        with self._trava:
            inicio, n = self._contagem.get(chave, (agora, 0))
            if agora - inicio >= self.janela:
                inicio, n = agora, 0
            if n >= self.limite:
                return False, max(1, int(self.janela - (agora - inicio)) + 1)
            self._contagem[chave] = (inicio, n + 1)
            return True, 0


# --- P0: backup e restauração provados por hash -----------------------------
def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def criar_backup(origem: str | Path, destino_zip: str | Path) -> dict:
    origem, destino_zip = Path(origem), Path(destino_zip)
    manifesto = {}
    with zipfile.ZipFile(destino_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(origem.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(origem))
                manifesto[rel] = _hash(p)
                z.write(p, rel)
        z.writestr("MANIFESTO-BACKUP.json", json.dumps(manifesto, indent=2, sort_keys=True))
    return manifesto


def restaurar_backup(zip_path: str | Path, destino: str | Path) -> dict:
    destino = Path(destino)
    destino.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        manifesto = json.loads(z.read("MANIFESTO-BACKUP.json"))
        for nome in z.namelist():
            if nome == "MANIFESTO-BACKUP.json":
                continue
            alvo = (destino / nome).resolve()
            if destino.resolve() not in alvo.parents:  # zip-slip
                raise PlataformaErro(f"backup reprovado: caminho fora do destino: {nome}")
            alvo.parent.mkdir(parents=True, exist_ok=True)
            alvo.write_bytes(z.read(nome))
    divergencias = [rel for rel, h in manifesto.items()
                    if not (destino / rel).exists() or _hash(destino / rel) != h]
    if divergencias:
        raise PlataformaErro(f"restauração divergiu em: {divergencias}")
    return {"arquivos": len(manifesto), "divergencias": 0}


# --- P1: SDK de conector + kit de certificação ------------------------------
METODOS_CONECTOR = ("descobrir_esquema", "ler_incremental", "watermark_atual")


def certificar_conector(conector) -> list[str]:
    """Bateria mínima: interface completa + erro padronizado, sem tocar a fonte."""
    erros = [f"conector sem método obrigatório: {m}"
             for m in METODOS_CONECTOR if not callable(getattr(conector, m, None))]
    if not getattr(conector, "nome", None):
        erros.append("conector sem nome declarado")
    if getattr(conector, "somente_leitura", None) is not True:
        erros.append("conector precisa declarar somente_leitura=True na origem")
    return erros


# --- P1: pacotes de domínio como configuração -------------------------------
PACOTES_DOMINIO = {
    "varejo": {"vocabulario": ["produto", "loja", "ticket"],
               "kpis": ["receita", "ticket_medio", "conversao"],
               "denominadores": {"conversao": "visitas"}},
    "rh": {"vocabulario": ["funcionario", "admissao", "desligamento"],
           "kpis": ["headcount", "turnover", "tempo_de_casa"],
           "denominadores": {"turnover": "headcount_medio"}},
    "pesquisa_mercado": {"vocabulario": ["respondente", "amostra", "margem"],
                         "kpis": ["nps", "satisfacao", "penetracao"],
                         "denominadores": {"nps": "respondentes_validos"}},
}


def pacote_dominio(nome: str, sobrescrita: dict | None = None) -> dict:
    if nome not in PACOTES_DOMINIO and not sobrescrita:
        raise PlataformaErro(f"domínio '{nome}' sem pacote nem configuração declarada")
    base = json.loads(json.dumps(PACOTES_DOMINIO.get(nome, {})))
    base.update(sobrescrita or {})  # nicho novo = configuração, não código
    for campo in ("vocabulario", "kpis", "denominadores"):
        if not base.get(campo):
            raise PlataformaErro(f"pacote de domínio '{nome}' sem {campo} declarado")
    return base


# --- P1: template dourado (golden path) -------------------------------------
def gerar_template_dourado(manifesto: dict, destino: str | Path) -> list[str]:
    exigir_manifesto_valido(manifesto)
    destino = Path(destino)
    arquivos = {
        "manifesto.json": json.dumps(manifesto, ensure_ascii=False, indent=2),
        "README.md": (f"# {manifesto['empresa']} — {manifesto['nicho']}\n\n"
                      "Projeto gerado do manifesto confirmado. Sem os 5 portões, "
                      "o sistema só pergunta — não adivinha.\n"),
        "CHECKLIST.md": ("- [ ] manifesto confirmado\n- [ ] conector certificado\n"
                         "- [ ] ambientes selados\n- [ ] backup restaurado provado\n"
                         "- [ ] guia offline gerado\n- [ ] prova no aparelho real\n"),
        "contratos/README.md": "Contratos de entrada/saída versionados (semver).\n",
        "testes/README.md": "Defeito achado vira regressão aqui.\n",
    }
    for rel, conteudo in arquivos.items():
        alvo = destino / rel
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text(conteudo, encoding="utf-8")
    return sorted(arquivos)


# --- P2: contrato de execução (idempotência/retry) --------------------------
def chave_idempotencia(projeto: str, periodo: str, hash_entrada: str) -> str:
    return hashlib.sha256(f"{projeto}|{periodo}|{hash_entrada}".encode()).hexdigest()[:32]


def pode_retry(idempotente: bool, tentativa: int, maximo: int = 3) -> bool:
    return bool(idempotente) and tentativa < maximo
