"""CLI principal da Plataforma de Dados (motor_lake)."""
import argparse
import functools
import sys
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from descoberta import descobrir
from motor_lake import config as cfg
from motor_lake.caminhos import BRONZE, CONTROLE, PAINEL, raiz_do_lake
from motor_lake.limpeza import chave_texto
from motor_lake.motor import padrao_da_tabela, processar
from motor_lake.painel import gerar_indice_paineis, gerar_painel


def _validar_descoberta(raiz, projetos):
    """Bloqueia publicação se houver fonte sem rota explícita ou abas não mapeadas."""
    bronze = raiz / BRONZE
    controle = raiz / CONTROLE
    legado = raiz / "bronze"
    if legado.is_dir() and any(p.is_file() for p in legado.rglob("*")):
        return False, {"arquivos": 0, "relatorios": [], "erros_leitura": [], "propostas": [], "relatorio_excel": None}, (
            "Existe um Bronze legado com fontes ainda não inventariadas. Migre para 1_bronze e rode a descoberta antes de publicar."
        )
    inventario = descobrir(bronze, controle, projetos.keys())
    if inventario["erros_leitura"]:
        return False, inventario, "Há arquivos do Bronze que não puderam ser lidos. Consulte o relatório Erros."

    por_projeto = {nome: [] for nome in projetos}
    desconhecidos = set()
    soltos = []
    for rel in inventario["relatorios"]:
        partes = Path(rel["localizacao"]).parts
        if len(partes) < 2:
            soltos.append(rel["localizacao"])
        elif partes[0] in por_projeto:
            por_projeto[partes[0]].append(rel)
        else:
            desconhecidos.add(partes[0])

    if soltos:
        sugestoes = {p["Arquivo"]: p["Projeto sugerido"] for p in inventario.get("propostas", [])}
        detalhe = [f"{arquivo} -> {sugestoes[Path(arquivo).name]}" for arquivo in soltos
                   if Path(arquivo).name in sugestoes]
        mensagem = "Ha fontes soltas na raiz do Bronze: " + ", ".join(soltos)
        if detalhe:
            mensagem += ". Candidatos por nome/cabecalhos: " + "; ".join(detalhe)
        mensagem += ". Confirme as regras de negocio e cadastre o projeto antes de publicar."
        return False, inventario, mensagem
    if desconhecidos:
        return False, inventario, "Há pastas de projeto sem regras aprovadas: " + ", ".join(sorted(desconhecidos))

    for nome, fontes in por_projeto.items():
        if not fontes:
            continue
        pasta = bronze / nome
        tabelas = projetos[nome].get("tabelas", {})
        for rel in fontes:
            caminho = pasta / Path(rel["localizacao"]).relative_to(nome)
            tabelas_do_arquivo = [
                (nt, tabela) for nt, tabela in tabelas.items()
                if any(p.is_file() and p.resolve() == caminho.resolve()
                       for p in pasta.glob(padrao_da_tabela(tabela)))
            ]
            if not tabelas_do_arquivo:
                return False, inventario, (
                    f"A fonte {rel['localizacao']} n\u00e3o corresponde a nenhuma tabela configurada. "
                    "Defina uma rota expl\u00edcita antes de publicar."
                )
            abas_com_dados = [
                (idx, aba) for idx, aba in enumerate(rel["abas"])
                if aba.get("linhas_de_dados_apos_cabecalho_candidato", 0) > 0
            ]
            for indice_aba, aba in abas_com_dados:
                if any(c.get("cabecalho_vazio") for c in aba["colunas"]):
                    return False, inventario, f"A aba '{aba['aba']}' de {rel['localizacao']} tem cabeçalho vazio."
                if any(c.get("cabecalho_duplicado") for c in aba["colunas"]):
                    return False, inventario, f"A aba '{aba['aba']}' de {rel['localizacao']} tem cabeçalhos repetidos."
                mapeadas = []
                for nt, tabela in tabelas_do_arquivo:
                    selecao = tabela.get("aba")
                    if selecao is None:
                        selecao = 0
                    if selecao == indice_aba or selecao == aba["aba"]:
                        mapeadas.append(nt)
                if len(mapeadas) != 1:
                    return False, inventario, (
                        f"A aba '{aba['aba']}' de {rel['localizacao']} está mapeada para "
                        f"{len(mapeadas)} tabelas. Cada aba com dados precisa de uma tabela explicitamente configurada."
                    )
                tabela = tabelas[mapeadas[0]]
                try:
                    linha_configurada = int(tabela.get("cabecalho_linha", 1))
                except (TypeError, ValueError):
                    return False, inventario, (
                        f"A tabela '{mapeadas[0]}' precisa de um valor inteiro em 'cabecalho_linha'."
                    )
                if linha_configurada < 1 or aba.get("linha_cabecalho_candidata") != linha_configurada:
                    return False, inventario, (
                        f"A aba '{aba['aba']}' de {rel['localizacao']} tem a linha "
                        f"{aba.get('linha_cabecalho_candidata')} como candidata a cabe\u00e7alho, "
                        f"mas a tabela '{mapeadas[0]}' declara a linha {linha_configurada}. "
                        "Confirme em config/projetos.yaml antes de publicar."
                    )
                declaradas = set()
                faltantes = []
                chave = set(cfg._lista(tabela.get("chave")))
                encontradas = {chave_texto(x) for x in aba["cabecalhos_candidatos"] if x}
                for nome_coluna, definicao in (tabela.get("colunas") or {}).items():
                    definicao = definicao or {}
                    origem = definicao.get("origem", nome_coluna)
                    alternativas = cfg._lista(origem)
                    normalizadas = {chave_texto(x) for x in alternativas if x is not None}
                    declaradas.update(normalizadas)
                    obrigatoria = bool(definicao.get("obrigatoria")) or nome_coluna in chave
                    if obrigatoria and not (normalizadas & encontradas):
                        faltantes.append(nome_coluna)
                novas = sorted(encontradas - declaradas)
                if faltantes or novas:
                    return False, inventario, (
                        f"Os cabeçalhos da aba '{aba['aba']}' em {rel['localizacao']} mudaram. "
                        f"Colunas obrigatórias ausentes: {faltantes}; sem mapeamento: {novas}. Revise antes de publicar."
                    )
    return True, inventario, ""


def cmd_rodar(alvo: str) -> None:
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    aprovado, inventario, motivo = _validar_descoberta(raiz, projetos)
    abas_lidas = [a for r in inventario["relatorios"] for a in r["abas"]]
    print(f"Descoberta: {inventario['arquivos']} arquivos, {len(abas_lidas)} abas, "
          f"{sum(a['linhas_fisicas_lidas'] for a in abas_lidas):,} linhas percorridas.".replace(",", "."))
    if inventario["relatorio_excel"]:
        print(f"Relatório de descoberta e erros: {inventario['relatorio_excel']}")
    if not aprovado:
        print(f"Publicação pausada: {motivo}")
        return
    nomes = list(projetos) if alvo == "todos" else [alvo]
    for nome in nomes:
        r = processar(nome, raiz_lake=raiz)
        if r.get("publicado"):
            print(f"✅ [{nome}] publicado em {r['segundos']}s")
            gerar_painel(nome, projetos[nome], raiz)
        elif r.get("sem_planilhas"):
            print(f"ℹ️  [{nome}] sem planilhas em {r['sem_planilhas']}")
        else:
            print(f"❌ [{nome}] não publicado: {r.get('erros_de_configuracao') or [v for v in r.get('validacoes', []) if not v[2]]}")
    gerar_indice_paineis(raiz)


def cmd_validar() -> None:
    """Valida os YAMLs de configuração sem rodar esteira nenhuma."""
    from motor.conexao import carregar_config_bancos
    from motor_lake.validacao_config import ConfiguracaoInvalida, validar_eventos
    from transformacao import eventos as ev
    falhas = 0
    for rotulo, acao in (("config/projetos.yaml", lambda: cfg.carregar()),
                         ("config/bancos.yaml", carregar_config_bancos)):
        try:
            acao()
            print(f"✅ {rotulo} válido")
        except ConfiguracaoInvalida as erro:
            falhas += 1
            print(f"❌ {erro}")
    problemas = validar_eventos(ev.carregar())
    if problemas:
        falhas += 1
        print("❌ regras/eventos.yaml:\n- " + "\n- ".join(problemas))
    else:
        print("✅ regras/eventos.yaml válido")
    if falhas:
        raise SystemExit(1)


def cmd_descobrir() -> None:
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    inventario = descobrir(raiz / BRONZE, raiz / CONTROLE, projetos.keys())
    abas = [a for rel in inventario["relatorios"] for a in rel["abas"]]
    print("DESCOBERTA COMPLETA DO BRONZE")
    print(f"  Arquivos: {inventario['arquivos']}")
    print(f"  Abas percorridas: {len(abas)}")
    print(f"  Linhas percorridas: {sum(a['linhas_fisicas_lidas'] for a in abas):,}".replace(",", "."))
    print(f"  Colunas verificadas: {sum(len(a['colunas']) for a in abas):,}".replace(",", "."))
    print(f"  Falhas de leitura: {len(inventario['erros_leitura'])}")
    for proposta in inventario.get("propostas", []):
        print(f"  Candidato: {proposta['Arquivo']} -> {proposta['Projeto sugerido']} "
              f"({proposta['Compatibilidade estrutural']}; requer confirmacao)")
    if inventario.get("relatorio_excel"):
        print(f"  Relatorio de governanca: {inventario['relatorio_excel']}")
    print("Fontes soltas organizadas em subpastas candidatas apos a leitura completa.")


def cmd_painel(alvo: str) -> None:
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    nomes = list(projetos) if alvo == "todos" else [alvo]
    for nome in nomes:
        gerar_painel(nome, projetos[nome], raiz)
        print(f"📊 Painel gerado: {raiz / PAINEL / nome / 'index.html'}")
    idx = gerar_indice_paineis(raiz)
    print(f"🌐 Índice atualizado: {idx}")


def cmd_servir(porta: int = 8080) -> None:
    pasta = raiz_do_lake() / PAINEL
    pasta.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(pasta))
    srv = ThreadingHTTPServer(("127.0.0.1", porta), handler)
    url = f"http://127.0.0.1:{porta}/index.html"
    print(f"🌐 Servindo painéis em {url} (Ctrl+C para encerrar)")
    try:
        webbrowser.open(url)
    except (webbrowser.Error, OSError) as erro:
        print(f"Não foi possível abrir o navegador automaticamente: {erro}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor encerrado.")


def main() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        reconfigurar = getattr(fluxo, "reconfigure", None)
        if reconfigurar:
            reconfigurar(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description="Plataforma de Dados — motor_lake")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validar", help="Valida config/projetos.yaml, config/bancos.yaml e regras/eventos.yaml")
    sub.add_parser("descobrir", help="Le o Bronze, registra inconsistencias e organiza fontes soltas")
    p_rod = sub.add_parser("rodar", help="Roda um projeto ou 'todos'")
    p_rod.add_argument("projeto", nargs="?", default="todos")
    p_pan = sub.add_parser("painel", help="Gera os painéis HTML")
    p_pan.add_argument("projeto", nargs="?", default="todos")
    p_srv = sub.add_parser("servir", help="Abre o servidor local dos painéis")
    p_srv.add_argument("--porta", type=int, default=8080)
    args = p.parse_args()
    if args.cmd == "validar":
        cmd_validar()
    elif args.cmd == "descobrir":
        cmd_descobrir()
    elif args.cmd == "rodar":
        cmd_rodar(args.projeto)
    elif args.cmd == "painel":
        cmd_painel(args.projeto)
    elif args.cmd == "servir":
        cmd_servir(args.porta)


if __name__ == "__main__":
    main()
