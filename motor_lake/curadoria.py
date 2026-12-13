"""Curadoria do relatório completo: uma análise de cada coisa, sem exceção.

Regra do Gustavo: se a mesma pergunta/medida/dimensão já apareceu, ela
não aparece de novo em outra aba, painel ou tabela. Relatório completo
não é exaustivo — é curado por critério de analista sênior: cada
análise entra uma vez, com pergunta, leitura e decisão; o que ficar de
fora vai para o anexo de dados ou para a cobertura declarada.
"""
import re
import unicodedata

# Tetos de curadoria (genéricos, qualquer projeto). Configuráveis por
# projeto em analise.curadoria: {max_paineis, max_segmentos, ...}.
MAX_PAINEIS_DASHBOARD = 14
MAX_ANALISES_SEGMENTOS = 3
MAX_ANALISES_TENDENCIAS = 2
MAX_CRUZAMENTOS = 1


def _norm(valor):
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "_", texto.lower()).strip("_")


def chave_analise(medida=None, dimensao=None, pergunta=None, angulo=None,
                  recorte=None):
    """Identidade de uma análise.

    Mesma medida × mesma dimensão × mesmo recorte é a MESMA análise,
    mesmo que o ângulo mude de nome (ranking, participação, colunas e
    tabela do mesmo par não são quatro análises: são uma). Filtro,
    período ou operação diferentes são análises diferentes e não podem
    ser cortados como repetição. Sem medida/dimensão, vale a pergunta
    normalizada; sem pergunta, o ângulo.
    """
    if medida and dimensao:
        return ("par", _norm(medida), _norm(dimensao), _norm(recorte))
    if pergunta:
        return ("pergunta", _norm(pergunta), _norm(recorte))
    return ("angulo", _norm(angulo), _norm(recorte))


class RegistroAnalises:
    """Registro único do relatório inteiro: quem reivindicou, aparece.

    Cada aba/painel/tabela reivindica sua análise antes de desenhar;
    reivindicação repetida devolve False e o chamador pula o bloco,
    registrando o corte para a cobertura declarada.
    """

    def __init__(self):
        self._vistas = {}
        self.cortadas = []

    def reivindicar(self, chave, onde=""):
        if chave in self._vistas:
            self.cortadas.append((chave, onde, self._vistas[chave]))
            return False
        self._vistas[chave] = onde
        return True

    def ja_vista(self, chave):
        return chave in self._vistas

    @property
    def total(self):
        return len(self._vistas)


# Prioridade de permanência quando o teto corta: diversidade de
# perspectiva primeiro (resultado/confronto, tendência, ranking,
# participação de OUTRO par, fluxo, cruzamento, dispersão, qualidade).
# Ranking genérico e saldo/eficiência (ranking de taxa) ficam por último:
# perspectiva diferente (dispersão, evolução, recorte de tempo, estatística
# declarada) vale mais que outro ranking da mesma coisa.
_PRIORIDADE_ID = (
    "tendencia", "resultado-ved", "resultado-casa-fora",
    "resultado-forma", "resultado-ataque-defesa", "resultado-est-",
    "resultado-distribuicao", "resultado-placares",
    "resultado-recorte-turno", "resultado-recorte-decada",
    "resultado-evolucao", "resultado-recorte-fase", "fluxo", "heatmap", "composicao", "dispersao",
    "participacao-pizza", "ranking-", "colunas-", "participacao-rosca",
    "resultado-eficiencia", "resultado-saldo", "saldo", "acumulado",
    "qualidade",
)


def _prioridade(painel):
    pid = str(painel.get("id") or "")
    for i, prefixo in enumerate(_PRIORIDADE_ID):
        if pid.startswith(prefixo):
            return i
    return len(_PRIORIDADE_ID)


def curar_paineis(paineis, limite=MAX_PAINEIS_DASHBOARD):
    """Sem repetição e com teto: devolve (mantidos, cortados).

    Cortado = mesmo par medida×dimensão (ou mesma pergunta) de um
    painel anterior, ou excedente do teto. A ordem de leitura dos
    mantidos é a original; o corte escolhe por prioridade de
    perspectiva, não por ordem de chegada.
    """
    if isinstance(limite, bool) or not isinstance(limite, int) or limite < 0:
        raise ValueError("curadoria.max_paineis precisa ser inteiro maior ou igual a zero.")
    registro = RegistroAnalises()
    unicos, cortados = [], []
    for painel in paineis:
        chave = chave_analise(painel.get("medida"), painel.get("dimensao"),
                              painel.get("pergunta"), painel.get("angulo"),
                              painel.get("recorte"))
        # painéis de resultado têm pergunta própria e ângulo próprio:
        # a pergunta é a identidade (medida/dimensão vêm vazias)
        if registro.reivindicar(chave, painel.get("id") or ""):
            unicos.append(painel)
        else:
            cortados.append(painel)
    if len(unicos) > limite:
        ordenados = sorted(range(len(unicos)),
                           key=lambda i: (_prioridade(unicos[i]), i))
        manter = set(ordenados[:limite])
        cortados.extend(p for i, p in enumerate(unicos) if i not in manter)
        unicos = [p for i, p in enumerate(unicos) if i in manter]
    return unicos, cortados


def exposicao_minima_taxa(exposicoes):
    """Base mínima para ranking de taxa (eficiência, média, aproveitamento).

    Taxa com base pequena engana: quem disputou poucas temporadas não
    lidera ranking de eficiência sem contexto. O corte é a mediana da
    exposição do grupo — comparável de verdade, não metade dela.
    """
    valores = []
    for v in (exposicoes if exposicoes is not None else []):
        try:
            numero = float(v)
        except (TypeError, ValueError):
            continue
        if numero == numero and numero not in (float("inf"), float("-inf")):
            valores.append(numero)
    valores.sort()
    if not valores:
        return 0.0
    meio = len(valores) // 2
    if len(valores) % 2:
        return valores[meio]
    return (valores[meio - 1] + valores[meio]) / 2
