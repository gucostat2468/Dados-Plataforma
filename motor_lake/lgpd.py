"""Classificação LGPD por nome de coluna — fonte única.

Antes cada módulo tinha sua lista (catálogo, relatório de fonte,
relatório completo, dicionário DAX) e divergiam: ``cnpj`` e
``data_nascimento`` mascaravam num lugar e vazavam noutro. Agora a
regra mora aqui e todos chamam a mesma função.

Nome de produto/categoria não é dado pessoal: só ``nome`` sozinho ou
``nome`` de pessoa (cliente, colaborador, paciente...) classifica.
Classificação declarada no projeto continua mandando sobre o nome.
"""
import re
import unicodedata

_TOKENS_PESSOAIS = {
    "cpf", "cnpj", "email", "telefone", "celular", "endereco", "rg",
    "whatsapp", "senha", "password", "passaporte", "pis", "pasep",
    "nascimento", "aniversario", "sobrenome", "cep", "titular",
    "logradouro", "complemento", "diagnostico", "doenca", "cid",
    "salario", "remuneracao", "pix", "token", "segredo", "genero",
    "sexo", "raca", "religiao", "deficiencia", "prontuario",
}
_PESSOAS = {
    "cliente", "colaborador", "funcionario", "paciente", "pessoa",
    "titular", "responsavel", "aluno", "usuario", "mae", "pai",
    "contato", "vendedor", "medico", "professor",
}


def _tokens(nome):
    texto = unicodedata.normalize("NFKD", str(nome or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return [t for t in re.split(r"[^a-z0-9]+", texto.lower()) if t]


def eh_coluna_pessoal(nome) -> bool:
    """True se o nome da coluna indica dado pessoal (LGPD)."""
    tokens = _tokens(nome)
    if not tokens:
        return False
    conjunto = set(tokens)
    if conjunto & _TOKENS_PESSOAIS:
        return True
    if tokens == ["nome"] or conjunto >= {"nome", "completo"}:
        return True
    if "nome" in conjunto and conjunto & _PESSOAS:
        return True
    if conjunto >= {"e", "mail"}:
        return True
    if conjunto >= {"titulo", "eleitor"}:
        return True
    return False
