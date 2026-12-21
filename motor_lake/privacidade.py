"""Mascaramento de dados pessoais nas saídas publicadas (Fase 6, LGPD).

O mascaramento automático vem LIGADO por padrão (LGPD): cpf/email/
telefone + nome de pessoa/endereço mascaram mesmo sem declaração.
Desligar exige declaração explícita e consciente no projetos.yaml:

    privacidade:
      mascarar_automatico: false       # opt-out explícito (registrado)
      mascarar: [observacao]           # colunas extras pelo nome
      nao_mascarar: [nome]             # declaração vence a heurística:
                                       # esta coluna NÃO é dado pessoal

Ele é aplicado só nas cópias publicadas (Silver/Gold/relatórios), depois
de fatos e relatórios calculados: a análise interna continua íntegra e
nenhum dado pessoal identificável vai para a entrega. O Bronze continua
sendo a fonte recebida e nunca é versionado (ver .gitignore).
"""
import re

TIPOS_SENSIVEIS = {"cpf", "email", "telefone"}


def mascarar_valor(valor, tipo=None):
    """Mascara um valor pessoal mantendo só o mínimo para conferência."""
    if valor is None:
        return None
    texto = str(valor)
    if not texto.strip():
        return valor
    # membro -1 do star schema não é pessoa: "Não informado" mascarado
    # (n***) destruía o rótulo sem proteger ninguém (C-02)
    if texto.strip().casefold() in ("não informado", "nao informado"):
        return valor
    digitos = re.sub(r"\D", "", texto)
    if tipo == "cpf" or (len(digitos) == 11 and "@" not in texto and tipo is None):
        return f"***.***.***-{digitos[-2:]}" if len(digitos) >= 2 else "***"
    if tipo == "email" or "@" in texto:
        local, _, dominio = texto.partition("@")
        return f"{local[:1]}***@{dominio}" if dominio else "***"
    if tipo == "telefone" or len(digitos) >= 10:
        return f"***-****-{digitos[-4:]}" if len(digitos) >= 4 else "***"
    # Nome/texto livre: só a inicial de cada palavra.
    return " ".join(f"{parte[:1]}***" for parte in texto.split())


# Nome de pessoa/endereço pelo nome da coluna: quem liga o mascaramento
# automático espera que 'nome' também mascare — antes só cpf/email/
# telefone mascaravam e o nome inteiro ia para Silver/Gold/regras
# sugeridas. 'nome_produto'/'nome_cidade' não entram (não são pessoa).
_PESSOA = {"cliente", "colaborador", "funcionario", "paciente", "aluno",
           "responsavel", "titular", "vendedor", "atendente", "motorista",
           "entregador", "professor", "medico", "pessoa", "usuario",
           "contato", "beneficiario", "dependente", "mae", "pai"}


def _nome_de_pessoa(coluna: str, tabela=None) -> bool:
    from motor_lake.lgpd import eh_coluna_pessoal

    return eh_coluna_pessoal(coluna, tabela)


def colunas_sensiveis(projeto) -> dict:
    """{coluna: tipo} a mascarar, conforme a declaração do projeto."""
    privacidade = (projeto or {}).get("privacidade") or {}
    if not isinstance(privacidade, dict):
        privacidade = {}
    bruto = privacidade.get("mascarar") or []
    if isinstance(bruto, str):
        bruto = [bruto]  # "cpf" é uma coluna, não c/p/f
    declaradas = {str(c): None for c in bruto}
    # declaração explícita vence a heurística automática (C-02): coluna
    # declarada não-pessoal não mascara, mesmo que o nome sugira pessoa
    bruto_nao = privacidade.get("nao_mascarar") or []
    if isinstance(bruto_nao, str):
        bruto_nao = [bruto_nao]
    nao_mascarar = {str(c).casefold() for c in bruto_nao}
    # LGPD por padrão: sem declaração, mascara. Só o opt-out explícito
    # (mascarar_automatico: false) desliga — ausência nunca é consentimento.
    if privacidade.get("mascarar_automatico") is not False:
        for nome_tabela, tabela in (projeto.get("tabelas") or {}).items():
            for nome, coluna in (tabela.get("colunas") or {}).items():
                tipo = (coluna or {}).get("tipo")
                if tipo in TIPOS_SENSIVEIS:
                    declaradas.setdefault(nome, tipo)
                elif _nome_de_pessoa(nome, nome_tabela):
                    declaradas.setdefault(nome, None)
        if not declaradas:
            # marcador: automático ligado mesmo sem coluna conhecida na
            # config (fonte SQL/API) — texto livre e nome de coluna do
            # próprio DataFrame ainda mascaram
            declaradas["__automatico__"] = None
    for coluna in list(declaradas):
        if coluna.casefold() in nao_mascarar:
            del declaradas[coluna]
    if nao_mascarar:
        declaradas["__nao_mascarar__"] = tuple(sorted(nao_mascarar))
    return declaradas


_EMAIL_TEXTO = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CPF_FORMATADO = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_CNPJ_FORMATADO = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
_TELEFONE_TEXTO = re.compile(r"(?:\+55[\s-]?)?(?:\(\d{2}\)|\b\d{2})[\s-]?9?\d{4}[-\s]\d{4}\b")
_ONZE_DIGITOS = re.compile(r"\b\d{11}\b")
_CPF_ESPACADO = re.compile(r"\b\d{3} \d{3} \d{3} \d{2}\b")
_CEP_TEXTO = re.compile(r"\b\d{5}-\d{3}\b")
_RG_FORMATADO = re.compile(r"\b\d{2}\.\d{3}\.\d{3}-[\dXx]\b")


def _cpf_valido(digitos):
    if len(set(digitos)) == 1:
        return False
    for pos in (9, 10):
        soma = sum(int(digitos[i]) * (pos + 1 - i) for i in range(pos))
        if (soma * 10) % 11 % 10 != int(digitos[pos]):
            return False
    return True


def mascarar_texto_livre(texto):
    """CPF/CNPJ/e-mail/telefone escondidos num texto livre (observação,
    comentário) também são dado pessoal: mascara o padrão dentro da frase,
    mantendo o resto legível. Número de 11 dígitos só mascara se for CPF
    válido ou celular (DDD + 9), para não apagar pedido/protocolo."""
    if not isinstance(texto, str) or not texto:
        return texto
    texto = _EMAIL_TEXTO.sub(lambda m: mascarar_valor(m.group(), "email"), texto)
    texto = _CNPJ_FORMATADO.sub("**.***.***/****-**", texto)
    texto = _CPF_FORMATADO.sub(lambda m: mascarar_valor(m.group(), "cpf"), texto)
    texto = _CPF_ESPACADO.sub(
        lambda m: mascarar_valor(re.sub(r"\D", "", m.group()), "cpf"), texto)
    texto = _RG_FORMATADO.sub("**.***.***-*", texto)
    texto = _CEP_TEXTO.sub("*****-***", texto)
    texto = _TELEFONE_TEXTO.sub(
        lambda m: mascarar_valor(re.sub(r"\D", "", m.group()), "telefone"), texto)
    def _onze(m):
        digitos = m.group()
        if _cpf_valido(digitos):
            return mascarar_valor(digitos, "cpf")
        if digitos[2] == "9":
            return mascarar_valor(digitos, "telefone")
        return digitos
    return _ONZE_DIGITOS.sub(_onze, texto)


def mascarar_dataframe(df, sensiveis, tabela=None):
    """Cópia do DataFrame com as colunas sensíveis mascaradas.

    ``tabela`` dá o contexto: ``nome`` de catálogo (dim_rota = nome do CD,
    dim_curso) não mascara mesmo se outra tabela de pessoa usa ``nome``
    mascarado no mesmo projeto (C-02).
    """
    if df is None or len(df.columns) == 0:
        return df
    sensiveis = dict(sensiveis or {})
    automatico = "__automatico__" in sensiveis
    sensiveis.pop("__automatico__", None)
    nao_mascarar = {str(c).casefold()
                    for c in sensiveis.pop("__nao_mascarar__", ()) or ()}
    if not sensiveis and not automatico:
        return df
    from motor_lake.lgpd import eh_coluna_pessoal, entidade_da_tabela

    copia = df.copy()
    alvos = {str(c).casefold(): t for c, t in sensiveis.items()}
    catalogo = entidade_da_tabela(tabela) == "catalogo"

    def _sera_mascarada(coluna):
        base = re.sub(r"^original_", "", str(coluna).casefold())
        base = re.sub(r"_\d+$", "", base)
        if base in nao_mascarar:
            return False
        if base == "nome" and catalogo:
            return False
        return base in alvos or (automatico
                                and eh_coluna_pessoal(base, tabela))

    # texto livre de QUALQUER coluna: PII dentro da frase (observação com
    # CPF/e-mail/telefone) vazava inteiro mesmo com mascaramento ligado
    for coluna in copia.columns:
        if _sera_mascarada(coluna):
            continue
        serie = copia[coluna]
        if str(serie.dtype) in ("object", "category") or \
                str(serie.dtype).startswith(("string", "str")):
            if serie.astype(str).str.contains(
                    r"@|\d{3}\.\d{3}|\d{4}[-\s]\d{4}|\b\d{11}\b|"
                    r"\d{3} \d{3} \d{3} \d{2}|\d{5}-\d{3}",
                    regex=True).any():
                copia[coluna] = serie.map(mascarar_texto_livre)
    for coluna in copia.columns:
        base = str(coluna).casefold()
        base = re.sub(r"^original_", "", base)
        base_sem_sufixo = re.sub(r"_\d+$", "", base)
        tipo = alvos.get(base, alvos.get(base_sem_sufixo, ""))
        if tipo == "" and automatico and eh_coluna_pessoal(base_sem_sufixo, tabela):
            tipo = None
        if not _sera_mascarada(coluna):
            tipo = ""
        if tipo != "":
            copia[coluna] = copia[coluna].map(
                lambda v, t=tipo: mascarar_valor(v, t))
    return copia


def mascarar_tabelas(tabelas, sensiveis):
    return {nome: mascarar_dataframe(df, sensiveis, tabela=nome)
            for nome, df in tabelas.items()}


def sensiveis_para_relatorio(sensiveis, agrupar_por):
    """Sensíveis ajustados ao contexto do relatório: agrupou por
    ``dim_rota.nome`` (catálogo), o ``nome`` publicado é rótulo de CD e
    não mascara; agrupou por nome de pessoa, mascara como sempre."""
    from motor_lake.lgpd import entidade_da_tabela
    agrupamentos = [str(g) for g in (agrupar_por or [])]
    nomes = [g for g in agrupamentos if g.rsplit(".", 1)[-1] == "nome"]
    if not nomes:
        return sensiveis
    if any(entidade_da_tabela(g.rsplit(".", 1)[0]) != "catalogo"
           for g in nomes if "." in g) or any("." not in g for g in nomes):
        return sensiveis
    ajustados = dict(sensiveis or {})
    atuais = {str(c).casefold()
              for c in ajustados.get("__nao_mascarar__", ()) or ()}
    ajustados["__nao_mascarar__"] = tuple(sorted(atuais | {"nome"}))
    return ajustados
