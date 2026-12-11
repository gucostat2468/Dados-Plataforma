"""Mascaramento de dados pessoais nas saídas publicadas (Fase 6, LGPD).

O mascaramento é opcional e declarado por projeto no projetos.yaml:

    privacidade:
      mascarar_automatico: true        # colunas cpf/email/telefone
      mascarar: [nome, endereco]       # colunas extras pelo nome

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


def colunas_sensiveis(projeto) -> dict:
    """{coluna: tipo} a mascarar, conforme a declaração do projeto."""
    privacidade = projeto.get("privacidade") or {}
    declaradas = {str(c): None for c in privacidade.get("mascarar") or []}
    if privacidade.get("mascarar_automatico"):
        for tabela in (projeto.get("tabelas") or {}).values():
            for nome, coluna in (tabela.get("colunas") or {}).items():
                tipo = (coluna or {}).get("tipo")
                if tipo in TIPOS_SENSIVEIS:
                    declaradas.setdefault(nome, tipo)
    return declaradas


def mascarar_dataframe(df, sensiveis):
    """Cópia do DataFrame com as colunas sensíveis mascaradas."""
    if not sensiveis or df is None or len(df.columns) == 0:
        return df
    copia = df.copy()
    for coluna, tipo in sensiveis.items():
        # a coluna e suas cópias de auditoria (original_<coluna> na quarentena
        # e nas duplicadas) — sem isso o valor íntegro vazava pelo relatório
        for alvo in (coluna, f"original_{coluna}"):
            if alvo in copia.columns:
                copia[alvo] = copia[alvo].map(lambda v: mascarar_valor(v, tipo))
    return copia


def mascarar_tabelas(tabelas, sensiveis):
    return {nome: mascarar_dataframe(df, sensiveis) for nome, df in tabelas.items()}
