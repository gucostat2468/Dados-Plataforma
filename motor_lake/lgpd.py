"""Classificação LGPD por nome de coluna — fonte única.

Antes cada módulo tinha sua lista (catálogo, relatório de fonte,
relatório completo, dicionário DAX) e divergiam: ``cnpj`` e
``data_nascimento`` mascaravam num lugar e vazavam noutro. Agora a
regra mora aqui e todos chamam a mesma função.

Nome de produto/categoria não é dado pessoal: só ``nome`` sozinho ou
``nome`` de pessoa (cliente, colaborador, paciente...) classifica.
Com o CONTEXTO da tabela, ``nome`` de catálogo (CD, curso, produto...)
não mascara — mascarar o nome do centro de distribuição destruía o
rótulo do relatório sem proteger ninguém (C-02). Sem contexto, ``nome``
sozinho continua pessoal (na dúvida, protege). Classificação declarada
no projeto (``privacidade.nao_mascarar``) manda sobre a heurística.
"""
import re
import unicodedata

_TOKENS_PESSOAIS = {
    "cpf", "cnpj", "email", "telefone", "celular", "endereco", "rg",
    "whatsapp", "senha", "password", "passaporte", "pis", "pasep",
    "nascimento", "aniversario", "sobrenome", "cep", "titular",
    "logradouro", "complemento", "diagnostico", "doenca", "cid",
    "salario", "remuneracao", "pix", "token", "segredo", "genero",
    "raca", "religiao", "deficiencia", "prontuario",
    "documento", "cnh", "matricula", "login",
    "conta", "cartao", "agencia",
}
# Fora da lista de propósito: "sexo" (atributo demográfico agregado,
# não identifica ninguém sozinho) e "latitude"/"longitude" (coordenada
# do lugar/loja/CD — mascarar destruía o mapa deck.gl, que virava 100%
# "Não informado"). Quem precisar proteger coordenada de pessoa declara
# em privacidade.mascarar; a declaração explícita continua mandando.
_PESSOAS = {
    "cliente", "colaborador", "funcionario", "paciente", "pessoa",
    "titular", "responsavel", "aluno", "usuario", "mae", "pai",
    "contato", "vendedor", "medico", "professor", "motorista",
    "respondente", "atendente", "entregador", "beneficiario",
    "dependente", "socio",
}
# Entidades de catálogo: o "nome" delas é rótulo de negócio, não pessoa.
_CATALOGO = {
    "cd", "centro", "distribuicao", "curso", "produto", "categoria",
    "departamento", "cargo", "rota", "loja", "filial", "empresa",
    "transportadora", "convenio", "especialidade", "disciplina",
    "segmento", "canal", "onda", "questionario", "estadio", "clube",
    "cidade", "estado", "regiao", "marca", "servico", "plano",
    "equipamento", "veiculo", "fornecedor", "turma", "escola",
    "unidade", "setor", "area", "grupo", "tipo", "status", "hospital",
    "banco", "conta_contabil", "centro_custo", "projeto", "campanha",
}


def entidade_da_tabela(tabela):
    """'pessoa', 'catalogo' ou None, pelo nome da tabela/dimensão."""
    tokens = [{"cds": "cd"}.get(t, t[:-1] if len(t) > 3 and t.endswith("s") else t)
              for t in _tokens(tabela)
              if t not in ("dim", "fato", "tb", "tbl")]
    conjunto = set(tokens)
    if conjunto & _PESSOAS:
        return "pessoa"
    if conjunto & _CATALOGO:
        return "catalogo"
    return None


def _tokens(nome):
    bruto = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(nome or ""))
    bruto = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", bruto)
    texto = unicodedata.normalize("NFKD", bruto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return [t for t in re.split(r"[^a-z0-9]+", texto.lower()) if t]


def eh_coluna_pessoal(nome, tabela=None) -> bool:
    """True se o nome da coluna indica dado pessoal (LGPD).

    ``tabela`` é o contexto: ``nome`` em tabela de catálogo (cds, cursos,
    dim_rota...) não é pessoa; ``categoria_cnh`` é atributo da habilitação
    (A/B/C/D/E), não o documento — só ``cnh``/``numero_cnh`` é pessoal.
    """
    tokens = _tokens(nome)
    if not tokens:
        return False
    conjunto = set(tokens)
    if "cnh" in conjunto and conjunto & {"categoria", "tipo", "classe"}:
        return False
    if conjunto & _TOKENS_PESSOAIS:
        return True
    if tokens == ["nome"] or conjunto >= {"nome", "completo"}:
        return entidade_da_tabela(tabela) != "catalogo"
    if "nome" in conjunto and conjunto & _PESSOAS:
        return True
    if conjunto >= {"e", "mail"}:
        return True
    if conjunto >= {"titulo", "eleitor"}:
        return True
    if "usuario" in conjunto and conjunto & {"id", "codigo", "login"}:
        return True
    return False
