"""Mascaramento de dados pessoais nas saídas publicadas (Fase 6, LGPD).

O mascaramento automático vem LIGADO por padrão (LGPD): cpf/email/
telefone + nome de pessoa/endereço mascaram mesmo sem declaração.
Desligar exige declaração explícita e consciente no projetos.yaml:

    privacidade:
      mascarar_automatico: false       # opt-out explícito (registrado)
      mascarar: [observacao]           # colunas extras pelo nome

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


def _nome_de_pessoa(coluna: str) -> bool:
    partes = str(coluna).lower().split("_")
    if partes[0] in ("endereco", "logradouro", "complemento"):
        return True
    if partes == ["nome"] or partes[:2] == ["nome", "completo"]:
        return True
    return partes[0] == "nome" and len(partes) > 1 and partes[1] in _PESSOA


def colunas_sensiveis(projeto) -> dict:
    """{coluna: tipo} a mascarar, conforme a declaração do projeto."""
    privacidade = projeto.get("privacidade") or {}
    declaradas = {str(c): None for c in privacidade.get("mascarar") or []}
    # LGPD por padrão: sem declaração, mascara. Só o opt-out explícito
    # (mascarar_automatico: false) desliga — ausência nunca é consentimento.
    if privacidade.get("mascarar_automatico") is not False:
        for tabela in (projeto.get("tabelas") or {}).values():
            for nome, coluna in (tabela.get("colunas") or {}).items():
                tipo = (coluna or {}).get("tipo")
                if tipo in TIPOS_SENSIVEIS:
                    declaradas.setdefault(nome, tipo)
                elif _nome_de_pessoa(nome):
                    declaradas.setdefault(nome, None)
    return declaradas


_EMAIL_TEXTO = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CPF_FORMATADO = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_CNPJ_FORMATADO = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
_TELEFONE_TEXTO = re.compile(r"(?:\+55[\s-]?)?(?:\(\d{2}\)|\b\d{2})[\s-]?9?\d{4}[-\s]\d{4}\b")
_ONZE_DIGITOS = re.compile(r"\b\d{11}\b")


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


def mascarar_dataframe(df, sensiveis):
    """Cópia do DataFrame com as colunas sensíveis mascaradas."""
    if not sensiveis or df is None or len(df.columns) == 0:
        return df
    copia = df.copy()
    # texto livre de QUALQUER coluna: PII dentro da frase (observação com
    # CPF/e-mail/telefone) vazava inteiro mesmo com mascaramento ligado
    for coluna in copia.columns:
        if copia[coluna].dtype == object:
            serie = copia[coluna]
            if serie.astype(str).str.contains(r"@|\d{3}\.\d{3}|\d{4}[-\s]\d{4}|\b\d{11}\b",
                                              regex=True).any():
                copia[coluna] = serie.map(mascarar_texto_livre)
    for coluna, tipo in sensiveis.items():
        # a coluna e suas cópias de auditoria (original_<coluna> na quarentena
        # e nas duplicadas) — sem isso o valor íntegro vazava pelo relatório
        for alvo in (coluna, f"original_{coluna}"):
            if alvo in copia.columns:
                copia[alvo] = copia[alvo].map(lambda v: mascarar_valor(v, tipo))
    return copia


def mascarar_tabelas(tabelas, sensiveis):
    return {nome: mascarar_dataframe(df, sensiveis) for nome, df in tabelas.items()}
