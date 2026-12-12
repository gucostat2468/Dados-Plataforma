"""Cria tabelas de treino realistas (com sujeiras reais) no banco PostgreSQL configurado em PG_TREINO_URL."""
import argparse
import random
from datetime import datetime, timedelta

from sqlalchemy import text

from motor.conexao import carregar_config_bancos, criar_engine_banco


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Cria e popula as tabelas de treino (clientes, produtos, vendas) "
                    "no PostgreSQL configurado em PG_TREINO_URL, com sujeiras propositais "
                    "para exercitar quarentena, deduplicação e o membro 'Não informado'.")
    parser.parse_args()
    bancos = carregar_config_bancos()
    engine = criar_engine_banco(bancos["treino_erp"])
    rng = random.Random(42)

    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS public.vendas, public.clientes, public.produtos, public.log_sistema CASCADE"))

        conn.execute(text("""
            CREATE TABLE public.clientes (
                id_cliente INTEGER PRIMARY KEY,
                nome_cliente TEXT,
                email TEXT,
                cidade TEXT,
                estado TEXT
            );
            CREATE TABLE public.produtos (
                id_produto INTEGER PRIMARY KEY,
                nome_produto TEXT,
                categoria TEXT,
                marca TEXT
            );
            CREATE TABLE public.vendas (
                id_venda INTEGER,
                id_cliente INTEGER,
                id_produto INTEGER,
                data_venda TEXT,
                valor_bruto TEXT,
                desconto NUMERIC(10,2),
                quantidade INTEGER,
                status TEXT,
                atualizado_em TIMESTAMP
            );
            CREATE TABLE public.log_sistema (
                id_log SERIAL PRIMARY KEY,
                mensagem TEXT,
                criado_em TIMESTAMP DEFAULT NOW()
            );
        """))

        cidades = [("  São Paulo  ", "sp"), ("Campinas", "SP"), ("Rio de Janeiro", "rj"), ("Curitiba", "PR"), ("Belo Horizonte", "mg")]
        for i in range(1, 51):
            cid, uf = rng.choice(cidades)
            conn.execute(
                text("INSERT INTO public.clientes VALUES (:id, :n, :e, :c, :u)"),
                {"id": i, "n": f"Cliente {i}", "e": f"cliente{i}@exemplo.com", "c": cid, "u": uf},
            )

        prods = [
            (1, "Notebook Pro 16", "Notebooks", "Apple"),
            (2, "Smartphone Ultra", "Smartphones", "Samsung"),
            (3, "Smart TV 65 4K", "TVs", "LG"),
            (4, "Monitor 27 IPS", "Monitores", "Dell"),
            (5, "Fone Bluetooth ANC", "Acessórios", "Sony"),
        ]
        for pid, pn, cat, m in prods:
            conn.execute(
                text("INSERT INTO public.produtos VALUES (:id, :n, :c, :m)"),
                {"id": pid, "n": pn, "c": cat, "m": m},
            )

        base_dt = datetime(2026, 1, 1)
        for v_id in range(1, 301):
            dt = base_dt + timedelta(days=rng.randint(0, 119))
            dt_str = dt.strftime("%d/%m/%Y") if v_id % 3 == 0 else dt.strftime("%Y-%m-%d")
            val = round(rng.uniform(350.0, 8500.0), 2)
            val_str = f"R$ {val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if v_id % 2 == 0 else str(val)
            desc = round(val * rng.choice([0.0, 0.05, 0.10]), 2)
            cid = rng.randint(1, 50) if v_id != 10 else 999  # 999 = cliente inexistente -> vira -1 Kimball!
            status = "cancelado" if v_id % 25 == 0 else "concluido"
            conn.execute(
                text("INSERT INTO public.vendas VALUES (:vid, :cid, :pid, :dt, :vb, :d, :q, :st, :at)"),
                {"vid": v_id, "cid": cid, "pid": rng.randint(1, 5), "dt": dt_str, "vb": val_str, "d": desc, "q": rng.randint(1, 4), "st": status, "at": dt},
            )

        # Injetar sujeiras propositais para testar Quarentena + Deduplicação + Kimball:
        conn.execute(text("INSERT INTO public.vendas VALUES (301, 1, 1, '2026-03-10', 'R$ 345.594.048,00', 0, 1, 'concluido', NOW())"))  # outlier extremo -> quarentena
        conn.execute(text("INSERT INTO public.vendas VALUES (302, 2, 2, '2026-03-11', '-450.00', 0, 1, 'concluido', NOW())"))            # negativo -> quarentena
        conn.execute(text("INSERT INTO public.vendas VALUES (303, 3, 3, 'DATA_INVALIDA', '1200.00', 0, 1, 'concluido', NOW())"))         # data inválida -> sk_tempo=-1
        conn.execute(text("INSERT INTO public.vendas SELECT * FROM public.vendas WHERE id_venda <= 5"))                                  # 5 duplicatas -> deduplicadas
        conn.execute(text("INSERT INTO public.log_sistema (mensagem) VALUES ('Tabela técnica que deve ser ignorada pelo padrão log_*')"))

    print("✅ Banco de treino populado com sucesso (clientes, produtos, vendas + log_sistema)!")
    print("👉 Teste agora:")
    print("   python rodar_sql.py --banco treino_erp --listar")
    print("   python rodar_sql.py --banco treino_erp --plano")
    print("   python rodar_sql.py --banco treino_erp")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError) as erro:
        # Ex.: PG_TREINO_URL faltando no .env — sem traceback cru.
        raise SystemExit(f"❌ {erro}") from erro
