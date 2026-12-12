"""Gerador de dados sintéticos reproduzíveis, multi-domínio (Fase 6).

Recria dados de treino do zero, sem nenhum dado real, para testar regra
nova, demonstrar a plataforma e treinar. Mesma semente = mesmos dados,
em qualquer máquina (só biblioteca padrão, sem dependência nova).

Uso:
    python gerador_sintetico.py varejo --linhas 1000 --semente 42 --saida dados_sinteticos/
    python gerador_sintetico.py nps    --linhas 500  --semente 7
    python gerador_sintetico.py rh     --linhas 300
    python gerador_sintetico.py supermercado --linhas 1000 --sujeiras

Domínios: varejo (pedidos), nps (respostas de pesquisa), rh
(colaboradores) e supermercado (vendas de itens). Com --sujeiras, injeta
problemas reais de planilha (espaços, caixa alta/baixa, duplicadas,
valores faltantes) para exercitar limpeza e quarentena.
"""
import argparse
import csv
import random
from datetime import date, timedelta
from pathlib import Path

NOMES = ["Ana", "Beto", "Carla", "Diego", "Elisa", "Fabio", "Gabi", "Heitor",
         "Igor", "Julia", "Kaique", "Lara", "Mario", "Nina", "Otavio", "Paula"]
SOBRENOMES = ["Silva", "Santos", "Oliveira", "Souza", "Costa", "Pereira",
              "Almeida", "Ferreira", "Rodrigues", "Gomes"]
CIDADES = [("São Paulo", "SP"), ("Campinas", "SP"), ("Belo Horizonte", "MG"),
           ("Curitiba", "PR"), ("Salvador", "BA"), ("Recife", "PE"),
           ("Fortaleza", "CE"), ("Porto Alegre", "RS")]
PRODUTOS = [("Teclado", "Periféricos", 199.90), ("Mouse", "Periféricos", 89.90),
            ("Monitor", "Monitores", 899.00), ("Notebook", "Computadores", 3499.00),
            ("Headset", "Áudio", 249.90), ("Cadeira", "Móveis", 1199.00)]
ITENS_MERCADO = [("Arroz 5kg", "Mercearia", 24.90), ("Feijão 1kg", "Mercearia", 8.49),
                 ("Leite 1L", "Laticínios", 5.99), ("Café 500g", "Mercearia", 18.90),
                 ("Banana kg", "Hortifruti", 6.49), ("Frango kg", "Açougue", 16.99)]
CANAIS = ["Loja", "Site", "App", "Telefone"]
DEPARTAMENTOS = ["Vendas", "Operações", "Financeiro", "Tecnologia", "Pessoas"]


def _nome(rng):
    return f"{rng.choice(NOMES)} {rng.choice(SOBRENOMES)}"


def _data(rng, ano=2026):
    return date(ano, 1, 1) + timedelta(days=rng.randrange(365))


def _sujar(rng, linhas):
    """Injeta sujeiras típicas de planilha real, de forma reproduzível."""
    for linha in linhas:
        if rng.random() < 0.05:
            for campo in list(linha):
                if isinstance(linha[campo], str):
                    linha[campo] = f"  {linha[campo].upper()} "
                    break
        if rng.random() < 0.03:
            campo = rng.choice(list(linha))
            linha[campo] = ""
    if linhas:
        linhas.extend([dict(linhas[0])] * max(1, len(linhas) // 100))  # duplicadas
    return linhas


def gerar(dominio, linhas=1000, semente=42, sujeiras=False, ano=2026):
    """Devolve lista de dicts sintéticos do domínio, reproduzível pela semente."""
    rng = random.Random(f"{dominio}:{semente}")
    saida = []
    for i in range(1, linhas + 1):
        if dominio == "varejo":
            produto, categoria, preco = rng.choice(PRODUTOS)
            cidade, uf = rng.choice(CIDADES)
            qtd = rng.randint(1, 5)
            saida.append({"pedido_id": i, "data": _data(rng, ano).isoformat(),
                          "cliente": _nome(rng), "cidade": cidade, "uf": uf,
                          "produto": produto, "categoria": categoria,
                          "canal": rng.choice(CANAIS), "quantidade": qtd,
                          "valor_item": round(preco * qtd, 2),
                          "status": rng.choice(["Entregue", "Entregue", "Cancelado", "Pendente"])})
        elif dominio == "nps":
            nota = rng.choices(range(11), weights=[2, 1, 1, 1, 2, 3, 4, 6, 8, 10, 12])[0]
            cidade, uf = rng.choice(CIDADES)
            saida.append({"resposta_id": i, "data": _data(rng, ano).isoformat(),
                          "cliente": _nome(rng), "cidade": cidade, "uf": uf,
                          "canal": rng.choice(CANAIS), "nota": nota,
                          "comentario": rng.choice(["Ótimo atendimento", "Demorou",
                                                     "Preço justo", "Voltaria a comprar", ""])})
        elif dominio == "rh":
            cidade, uf = rng.choice(CIDADES)
            saida.append({"colaborador_id": i, "nome": _nome(rng),
                          "departamento": rng.choice(DEPARTAMENTOS),
                          "cidade": cidade, "uf": uf,
                          "admissao": _data(rng, ano - rng.randint(0, 5)).isoformat(),
                          "salario": round(rng.uniform(2500, 15000), 2),
                          "ativo": rng.choice(["sim", "sim", "sim", "não"])})
        elif dominio == "supermercado":
            item, categoria, preco = rng.choice(ITENS_MERCADO)
            qtd = rng.randint(1, 8)
            saida.append({"venda_id": i, "data": _data(rng, ano).isoformat(),
                          "loja": rng.choice(["Loja Centro", "Loja Norte", "Loja Sul"]),
                          "item": item, "categoria": categoria, "quantidade": qtd,
                          "valor": round(preco * qtd, 2),
                          "pagamento": rng.choice(["Pix", "Crédito", "Débito", "Dinheiro"])})
        else:
            raise ValueError(f"domínio desconhecido: {dominio!r} "
                             "(use varejo, nps, rh ou supermercado)")
    return _sujar(rng, saida) if sujeiras else saida


DOMINIOS = ("varejo", "nps", "rh", "supermercado")


def main():
    parser = argparse.ArgumentParser(description="Gerador de dados sintéticos reproduzíveis")
    parser.add_argument("dominio", choices=DOMINIOS)
    parser.add_argument("--linhas", type=int, default=1000)
    parser.add_argument("--semente", type=int, default=42)
    parser.add_argument("--ano", type=int, default=2026)
    parser.add_argument("--sujeiras", action="store_true",
                        help="injeta espaços, caixa alta, faltantes e duplicadas")
    parser.add_argument("--saida", default="dados_sinteticos")
    args = parser.parse_args()
    if args.linhas < 1:
        parser.error("--linhas precisa ser pelo menos 1")
    linhas = gerar(args.dominio, args.linhas, args.semente, args.sujeiras, args.ano)
    destino = Path(args.saida)
    destino.mkdir(parents=True, exist_ok=True)
    arquivo = destino / f"{args.dominio}_sintetico.csv"
    with arquivo.open("w", newline="", encoding="utf-8") as fh:
        escritor = csv.DictWriter(fh, fieldnames=list(linhas[0]), delimiter=";")
        escritor.writeheader()
        escritor.writerows(linhas)
    print(f"{len(linhas)} linhas sintéticas de {args.dominio} em {arquivo} "
          f"(semente {args.semente})")


if __name__ == "__main__":
    main()
