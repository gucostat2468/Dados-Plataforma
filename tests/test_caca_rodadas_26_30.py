"""Caça a defeitos, rodadas 26-30: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 26: fontes reais combinadas em escala ---

def test_rodada26_exotico_tardio_duplicada_e_erro_claro(tmp_path):
    # Provado ao vivo com PostgreSQL 200 mil linhas + MariaDB 100 mil +
    # SQLite 50 mil na mesma rodada. Defeitos: tipo exótico depois da
    # linha 200 escapava da normalização (amostra), coluna duplicada de
    # consulta quebrava cru, range do PG não normalizava, boolean do PG
    # derrubava erros/governança, sem timeout/reconexão e erro do driver
    # saía cru.
    import sqlite3
    from decimal import Decimal

    import pandas as pd

    from motor.fontes import ErroFonte, _normalizar_tabela, ler_fonte, \
        validar_config_fonte
    from motor_lake.relatorios_qualidade import alertas_atipicos

    df = pd.DataFrame({"v": [1.0] * 250 + [Decimal("9.99")],
                       "j": ["x"] * 250 + [{"a": 1}]})
    out, norm = _normalizar_tabela(df)
    assert set(norm) == {"v", "j"}
    assert out.iloc[250]["v"] == 9.99 and out.iloc[250]["j"] == '{"a": 1}'
    dup, _ = _normalizar_tabela(pd.DataFrame([[1, 2]], columns=["a", "a"]))
    assert list(dup.columns) == ["a", "a_2"]

    # SQLite vivo com BLOB esparso (só no fim) pela leitura de fonte
    banco = tmp_path / "f.db"
    con = sqlite3.connect(banco)
    con.execute("create table t(id integer, extra blob)")
    con.executemany("insert into t values(?,?)",
                    [(i, None) for i in range(300)] + [(301, b"\x00\xff")])
    con.commit(); con.close()
    tabelas, linhagem = ler_fonte(
        "lite", {"tipo": "sqlite", "arquivo": str(banco), "tabelas": {"t": {}}})
    assert tabelas["t"].iloc[300]["extra"] == "<binário: 2 bytes>"
    assert linhagem[0]["colunas_normalizadas"] == ["extra"]

    # timeout configurável validado; inválido reprova com o campo exato
    base = {"tipo": "sqlite", "arquivo": str(banco), "tabelas": {"t": {}}}
    assert validar_config_fonte("lite", {**base, "timeout_segundos": 30}) == []
    assert any("timeout_segundos" in p for p in
               validar_config_fonte("lite", {**base, "timeout_segundos": -1}))

    # erro do driver vira frase clara (nunca traceback/URL crua)
    class Quebrado:
        def ler(self, *a, **k):
            raise RuntimeError("connection refused at 10.0.0.1\n[SQL: SELECT ...]")
        def fechar(self):
            pass
    try:
        ler_fonte("x", {"tipo": "postgresql", "conexao_env": "X_ENV",
                        "tabelas": {"t": {}}}, conector=Quebrado())
        raise AssertionError("não levantou")
    except ErroFonte as erro:
        assert "não consegui ler 't'" in str(erro) and "[SQL:" not in str(erro)

    # boolean não derruba os alertas de atípicos (quantile de bool)
    silver = {"vendas": pd.DataFrame({"ativo": [True, False] * 50,
                                      "valor": [float(i % 10) for i in range(99)]
                                      + [9999.0]})}
    projeto = {"tabelas": {"vendas": {"chave": [], "colunas": {
        "ativo": {"tipo": "inteiro"}, "valor": {"tipo": "numero"}}}}}
    alertas = alertas_atipicos(silver, projeto)
    assert len(alertas) == 1  # só o valor extremo, sem exceção


# --- Rodada 27: concorrência entre projetos ---

def test_rodada27_trava_flock_pid_reciclado_e_migracao_simultanea(tmp_path):
    # 6 projetos simultâneos no mesmo lake publicaram e diário/auditoria/
    # linhagem ficaram íntegros; mesmo projeto 2x foi barrado. Defeitos:
    # recuperação da trava por renomeação podia mover a trava NOVA de
    # outra rodada (duas rodadas do mesmo projeto juntas), pid reciclado
    # bloqueava por 6h e migração simultânea do lake antigo dava [ERRO].
    import os
    import socket
    import subprocess
    import sys

    import pytest

    from motor_lake.caminhos import migrar_pastas_antigas
    from motor_lake.motor import PastaEmUso, _inicio_do_processo, processar

    lake = tmp_path / "lake"
    (lake / "5_controle").mkdir(parents=True)
    trava = lake / "5_controle" / ".trava_p.lock"
    # pid vivo (o nosso) mas inicio_proc de outro nascimento = reciclado
    trava.write_text(f"pid={os.getpid()} host={socket.gethostname()} "
                     f"token=<redacted> inicio_proc=1", encoding="utf-8")
    with pytest.raises(FileNotFoundError):  # passou da trava, quebrou na config
        processar("p", raiz_lake=str(lake),
                  arquivo_config=str(tmp_path / "nada.yaml"))
    assert trava.read_text() == ""  # livre no fim, arquivo fica (flock)

    # flock segurado por outro processo barra na hora, sem mexer no conteúdo
    codigo = (
        "import fcntl, time, sys;"
        "f = open(sys.argv[1], 'r+'); fcntl.flock(f, fcntl.LOCK_EX);"
        "print('travou', flush=True); time.sleep(30)")
    proc = subprocess.Popen([sys.executable, "-c", codigo, str(trava)],
                            stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "travou"
        with pytest.raises(PastaEmUso, match="em andamento"):
            processar("p", raiz_lake=str(lake),
                      arquivo_config=str(tmp_path / "nada.yaml"))
    finally:
        proc.kill(); proc.wait()
    # dono morto: flock solta sozinho, próxima rodada passa
    with pytest.raises(FileNotFoundError):
        processar("p", raiz_lake=str(lake),
                  arquivo_config=str(tmp_path / "nada.yaml"))

    # migração simultânea: outra rodada já renomeou -> não é erro
    lake2 = tmp_path / "lake2"
    (lake2 / "bronze").mkdir(parents=True)
    (lake2 / "bronze" / "x.csv").write_text("a")
    mensagens = migrar_pastas_antigas(lake2)
    assert not any(m.startswith("[ERRO]") for m in mensagens)
    assert (lake2 / "1_bronze" / "x.csv").exists()
    assert migrar_pastas_antigas(lake2) == []  # segunda vez: nada a fazer
    assert _inicio_do_processo(os.getpid())  # nascimento legível no Linux


# --- Rodada 28: upgrade/migração de formato do lake ---

def test_rodada28_lake_antigo_migra_sem_perder_historico(tmp_path):
    # Defeitos: a trava criava 5_controle antes da migração e o _controle
    # antigo (diário) ficava órfão; bronze antigo + 1_bronze publicava
    # ignorando o arquivo antigo em silêncio; relatório removido deixava
    # JSON órfão no painel; projeto fora da config seguia no índice sem
    # marca. Provado com lake antigo completo + reprocesso pós-mudança.
    import json

    import yaml

    from motor_lake.motor import processar
    from motor_lake.painel import gerar_indice_paineis, gerar_painel

    lake = tmp_path / "lake"
    for pasta in ("bronze/loja", "_controle", "painel/loja"):
        (lake / pasta).mkdir(parents=True)
    linhas = ["id;data;canal;valor"] + [
        f"{i};2025-{(i % 12) + 1:02d}-15;Loja;{i},00" for i in range(1, 61)]
    (lake / "bronze/loja/vendas.csv").write_text("\n".join(linhas) + "\n")
    (lake / "_controle/execucoes.csv").write_text(
        "quando;projeto;publicado;linhas_bronze;duplicadas;quarentena;"
        "linhas_silver;validacoes_reprovadas;segundos\n"
        "2025-01-01 10:00:00;loja;True;10;0;0;10;0;1.0\n",
        encoding="utf-8-sig")
    projeto = {"loja": {
        "limite_quarentena_pct": 60,
        "tabelas": {"vendas": {"arquivos": "vendas*.csv", "chave": ["id"],
                    "colunas": {"id": {"tipo": "inteiro"},
                                "data": {"tipo": "data", "obrigatoria": True},
                                "canal": {"tipo": "texto"},
                                "valor": {"tipo": "numero", "minimo": 0}}}},
        "modelo": {"dimensoes": {"dim_canal": {"tabela": "vendas",
                                               "chave": "canal"}},
                   "fatos": {"fato_vendas": {"tabela": "vendas",
                             "grao": ["id"], "data": "data",
                             "dimensoes": ["dim_canal"],
                             "medidas": ["valor"]}}},
        "relatorios": {"por_canal": {"fato": "fato_vendas",
                       "agrupar_por": ["dim_canal.canal"],
                       "medidas": {"total": {"soma": "valor"}}}}}}
    cfg = tmp_path / "projetos.yaml"
    cfg.write_text(yaml.safe_dump(projeto), encoding="utf-8")
    r = processar("loja", raiz_lake=str(lake), arquivo_config=str(cfg),
                  raiz_projeto=tmp_path)
    assert r["publicado"]
    assert not (lake / "_controle").exists() and not (lake / "bronze").exists()
    # diário antigo preservado (formato velho guardado, não apagado)
    assert list((lake / "5_controle").glob("execucoes_ate_*.csv"))
    gerar_painel("loja", projeto["loja"], lake)
    assert (lake / "4_painel/loja/dados/por_canal.json").exists()

    # arquivo que chega na pasta ANTIGA depois: mescla e entra na rodada
    (lake / "bronze/loja").mkdir(parents=True)
    (lake / "bronze/loja/vendas_extra.csv").write_text(
        "id;data;canal;valor\n9999;2025-06-15;Loja;777,00\n")
    del projeto["loja"]["relatorios"]["por_canal"]
    cfg.write_text(yaml.safe_dump(projeto), encoding="utf-8")
    r = processar("loja", raiz_lake=str(lake), arquivo_config=str(cfg),
                  raiz_projeto=tmp_path)
    assert r["publicado"] and r["fatos"]["fato_vendas"] == 61
    gerar_painel("loja", projeto["loja"], lake)
    assert not (lake / "4_painel/loja/dados/por_canal.json").exists()

    # projeto fora da configuração: índice marca, não finge que é atual
    fantasma = lake / "4_painel/fantasma"
    fantasma.mkdir(parents=True)
    (fantasma / "manifesto.json").write_text(json.dumps(
        {"projeto": "fantasma", "titulo": "Fantasma", "descricao": "",
         "gerado_em": "01/01/2020 10:00", "relatorios": []}), encoding="utf-8")
    gerar_indice_paineis(lake, projetos_conhecidos={"loja"})
    indice = {x["projeto"]: x for x in
              json.loads((lake / "4_painel/paineis.json").read_text())}
    assert "não está mais na configuração" in indice["fantasma"]["descricao"]
    assert "não está mais" not in indice["loja"]["descricao"]


# --- Rodada 29: auditoria dos números narrados ---

def test_rodada29_numero_narrado_recalculado_dos_dados():
    # Armadilhas provadas ponta a ponta (varejo com devoluções + buraco
    # mensal; resultado virando de sinal): variação de -100 p/ +50 saía
    # "-150%", de 0 p/ 80 "inf", crescimento -180%, participação
    # 90,9%+45,5% com acumulado 136% e fatia negativa em pizza.
    import math

    import pandas as pd

    from motor_lake.analise_descritiva import rankings, tendencias

    def ctx(rel, regras):
        return {"projeto": {"relatorios": regras, "analise": {}},
                "relatorios": rel}

    df = pd.DataFrame({"ano_mes": ["2025-01", "2025-02", "2025-04", "2025-05"],
                       "total": [-100.0, 50.0, 0.0, 80.0]})
    regras = {"serie": {"agrupar_por": ["calendario.ano_mes"],
                        "medidas": {"total": {"soma": "valor"}}}}
    t = tendencias(ctx({"serie": (df, {"total": "moeda"})}, regras))[0]
    tab = t["tabela"]
    assert list(tab["Período"]) == ["2025-01", "2025-02", "2025-03",
                                    "2025-04", "2025-05"]  # grade com buraco
    variacoes = tab["Variação no período"].tolist()
    assert all(math.isnan(v) for v in variacoes)  # base <= 0 ou buraco
    assert t["crescimento_total"] is None

    # série saudável: número narrado = recalculado à mão
    df_ok = pd.DataFrame({"ano_mes": [f"2025-{m:02d}" for m in range(1, 13)],
                          "total": [100.0 * m for m in range(1, 13)]})
    t_ok = tendencias(ctx({"serie": (df_ok, {"total": "moeda"})}, regras))[0]
    assert t_ok["crescimento_total"] == 11.0  # 1200/100 - 1
    assert t_ok["tabela"]["Variação no período"].iloc[1] == 1.0

    df2 = pd.DataFrame({"canal": ["Loja", "Site", "App", "Devoluções"],
                        "total": [1000.0, 500.0, 100.0, -400.0]})
    regras2 = {"por_canal": {"agrupar_por": ["dim_canal.canal"],
                             "medidas": {"total": {"soma": "valor"}}}}
    r = rankings(ctx({"por_canal": (df2, {"total": "moeda"})}, regras2))[0]
    assert r["tem_negativo"] and r["top3_share"] is None
    assert r["tabela"]["Participação"].isna().all()
    assert r["total"] == 1200.0
    # sem negativo: participação soma 100% e top3 recalcula
    df3 = df2[df2["total"] > 0]
    r3 = rankings(ctx({"por_canal": (df3, {"total": "moeda"})}, regras2))[0]
    assert abs(r3["tabela"]["Participação"].sum() - 1.0) < 1e-9
    assert r3["top3_share"] == 1.0


# --- Rodada 30: bateria final completa ---

def test_rodada30_artefato_sem_carimbo_de_hora(tmp_path):
    # A bateria final pegou flakiness real: o star schema embutia
    # "gerado em HH:MM" e o Gold mudava de hash sem o dado mudar
    # (idempotência da rodada 16 quebrava ao virar o minuto).
    texto = (RAIZ / "motor_lake/star_schema_html.py").read_text(
        encoding="utf-8")
    assert "gerado_em" not in texto
