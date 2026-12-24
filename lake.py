"""CLI principal da Plataforma de Dados (motor_lake)."""
import argparse
import functools
import sys
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from descoberta import descobrir
from motor_lake import config as cfg
from motor_lake.caminhos import BRONZE, CONTROLE, GOLD, PAINEL, raiz_do_lake
from motor_lake.limpeza import chave_texto
from motor_lake.motor import _glob_sem_caixa, padrao_da_tabela, processar
from motor_lake.painel import gerar_indice_paineis, gerar_painel


def _validar_descoberta(raiz, projetos, alvo=None):
    """Bloqueia publicação se houver fonte sem rota explícita ou abas não mapeadas."""
    bronze = raiz / BRONZE
    controle = raiz / CONTROLE
    legado = raiz / "bronze"
    if legado.is_dir() and any(p.is_file() for p in legado.rglob("*")):
        return False, {"arquivos": 0, "relatorios": [], "erros_leitura": [], "propostas": [], "relatorio_excel": None}, (
            "Existe um Bronze legado com fontes ainda não inventariadas. Migre para 1_bronze e rode a descoberta antes de publicar."
        )
    # rodar UM projeto descobre só o bronze dele (+ soltos na raiz):
    # arquivo quebrado de outro projeto não bloqueia nem custa leitura
    inventario = descobrir(bronze, controle, projetos.keys(),
                           escopo=alvo if alvo and alvo != "todos" else None)
    if inventario["erros_leitura"]:
        return False, inventario, "Há arquivos do Bronze que não puderam ser lidos. Consulte o relatório Erros."

    por_projeto = {nome: [] for nome in
                   ([alvo] if alvo and alvo != "todos" and alvo in projetos
                    else projetos)}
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
                       for p in _glob_sem_caixa(pasta, padrao_da_tabela(tabela)))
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
    if alvo != "todos" and alvo not in projetos:
        raise SystemExit(f"❌ Projeto '{alvo}' não existe em "
                         f"config/projetos.yaml. Projetos: "
                         f"{', '.join(projetos)} (ou 'todos')")
    aprovado, inventario, motivo = _validar_descoberta(raiz, projetos, alvo)
    abas_lidas = [a for r in inventario["relatorios"] for a in r["abas"]]
    print(f"Descoberta: {inventario['arquivos']} arquivos, {len(abas_lidas)} abas, "
          f"{sum(a['linhas_fisicas_lidas'] for a in abas_lidas):,} linhas percorridas.".replace(",", "."))
    if inventario["relatorio_excel"]:
        print(f"Relatório de descoberta e erros: {inventario['relatorio_excel']}")
    if not aprovado:
        print(f"Publicação pausada: {motivo}")
        return
    nomes = list(projetos) if alvo == "todos" else [alvo]
    falhas = 0
    for nome in nomes:
        try:
            r = processar(nome, raiz_lake=raiz)
        except Exception as erro:  # um projeto quebrado não para os demais
            print(f"❌ [{nome}] erro inesperado: {erro}")
            falhas += 1
            continue
        for aviso in r.get("avisos_migracao") or []:
            print(f"   ⚠️ [{nome}] {aviso}")
        if r.get("publicado"):
            print(f"✅ [{nome}] publicado em {r['segundos']}s")
            if r.get("nuvem"):
                print(f"   Nuvem: {r['nuvem']['arquivos']} arquivos em "
                      f"{r['nuvem']['endereco']} (versão {r['nuvem']['versao']})")
            if r.get("aviso_nuvem"):
                print(f"   ⚠️ [{nome}] publicado local, mas o espelho na "
                      f"nuvem falhou: {r['aviso_nuvem']}")
            print(f"   Relatório completo: {raiz / GOLD / nome / f'{nome}_relatorio_completo.xlsx'}")
            print(f"   Erros/governança:   {raiz / GOLD / nome / f'{nome}_relatorio_erros.xlsx'}")
            try:
                gerar_painel(nome, projetos[nome], raiz)
                print(f"   Painel:             {raiz / PAINEL / nome / 'index.html'}")
            except Exception as erro:
                print(f"   ⚠️ [{nome}] publicado, mas o painel falhou: {erro}")
        elif r.get("sem_planilhas"):
            print(f"ℹ️  [{nome}] sem arquivos de dados em {r['sem_planilhas']}")
        else:
            # erro de execução (fonte fora do ar) também é falha e também
            # aparece: antes saía "não publicado: []" com código 0
            falhas += 1
            print(f"❌ [{nome}] não publicado: {r.get('erros_de_execucao') or r.get('erros_de_configuracao') or [v for v in r.get('validacoes', []) if not v[2]]}")
    gerar_indice_paineis(raiz, projetos.keys())
    if falhas:  # todos tentados, mas a saída avisa que algo quebrou
        raise SystemExit(1)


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
        if str(proposta.get("Estado", "")).startswith("Projeto cadastrado"):
            print(f"  ✅ {proposta['Arquivo']} já está no projeto "
                  f"{proposta['Projeto sugerido']} (cadastrado)")
        else:
            print(f"  Candidato: {proposta['Arquivo']} -> {proposta['Projeto sugerido']} "
                  f"({proposta['Compatibilidade estrutural']}; requer confirmacao)")
    if inventario.get("relatorio_excel"):
        print(f"  Relatorio de governanca: {inventario['relatorio_excel']}")
    print("Fontes soltas organizadas em subpastas candidatas apos a leitura completa.")


def cmd_painel(alvo: str) -> None:
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    if alvo != "todos" and alvo not in projetos:
        raise SystemExit(f"❌ Projeto '{alvo}' não existe em "
                         f"config/projetos.yaml. Projetos: "
                         f"{', '.join(projetos)} (ou 'todos')")
    nomes = list(projetos) if alvo == "todos" else [alvo]
    falhas = 0
    for nome in nomes:
        gerar_painel(nome, projetos[nome], raiz)
        print(f"📊 Painel gerado: {raiz / PAINEL / nome / 'index.html'}")
    idx = gerar_indice_paineis(raiz, projetos.keys())
    print(f"🌐 Índice atualizado: {idx}")



def cmd_versoes(alvo: str) -> None:
    """Lista as fotos do espelho na nuvem (time travel declarado)."""
    from motor_lake.nuvem import (destino_do_projeto, destino_nuvem)
    from motor_lake.time_travel import ErroTimeTravel, listar_versoes
    projetos = cfg.carregar()
    if alvo not in projetos:
        raise SystemExit(f"❌ Projeto '{alvo}' não existe em "
                         f"config/projetos.yaml. Projetos: "
                         f"{', '.join(projetos)}")
    destino = destino_nuvem()
    if destino is None:
        raise SystemExit("❌ DATALAKE_NUVEM não está definido no "
                         ".env: sem espelho na nuvem não há versões "
                         "para listar nem restaurar")
    try:
        info = listar_versoes(destino_do_projeto(destino, alvo))
    except ErroTimeTravel as erro:
        raise SystemExit(f"❌ {erro}") from erro
    if not info["versoes"]:
        print(f"Nenhuma versão no espelho do projeto '{alvo}'.")
        return
    for versao in info["versoes"]:
        marca = " ← vigente" if versao["vigente"] else ""
        print(f"{versao['versao']}  ({versao['arquivos']} "
              f"arquivo(s)){marca}")
    print("Para voltar uma foto: python lake.py restaurar "
          f"{alvo} <versao> --motivo \"por que voltar\"")


def cmd_restaurar(alvo: str, versao: str, motivo: str) -> None:
    """Volta o ponteiro do espelho para uma foto anterior, auditado."""
    from motor_lake.nuvem import (destino_do_projeto, destino_nuvem)
    from motor_lake.time_travel import (ErroTimeTravel,
                                        restaurar_versao)
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    if alvo not in projetos:
        raise SystemExit(f"❌ Projeto '{alvo}' não existe em "
                         f"config/projetos.yaml. Projetos: "
                         f"{', '.join(projetos)}")
    destino = destino_nuvem()
    if destino is None:
        raise SystemExit("❌ DATALAKE_NUVEM não está definido no "
                         ".env: sem espelho na nuvem não há foto "
                         "anterior para restaurar")
    try:
        resultado = restaurar_versao(
            alvo, projetos[alvo], destino_do_projeto(destino, alvo),
            versao, motivo, raiz / CONTROLE)
    except ErroTimeTravel as erro:
        raise SystemExit(f"❌ {erro}") from erro
    print(f"✅ Espelho de '{alvo}' voltou para a foto "
          f"{resultado['versao_restaurada']} "
          f"({resultado['arquivos']} arquivo(s)). "
          f"{resultado['aviso']}. Auditoria: "
          f"{resultado['auditoria']}")

def _ler_json_gold(raiz, projeto, nome_arquivo, padrao):
    import json
    caminho = raiz / GOLD / projeto / "_painel" / nome_arquivo
    if not caminho.exists():
        return padrao
    return json.loads(caminho.read_text(encoding="utf-8"))


def cmd_alertas(alvo: str) -> None:
    """Mostra alertas de negócio disparados (não envia nada)."""
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    if alvo not in projetos:
        raise SystemExit(f"❌ Projeto '{alvo}' não existe. "
                         f"Projetos: {', '.join(projetos)}")
    avisos = _ler_json_gold(raiz, alvo, "_alertas_negocio.json", [])
    disparados = [a for a in avisos if a.get("disparado")]
    if not avisos:
        print("Nenhum alerta de negócio declarado/publicado neste projeto "
              "(alertas_negocio no YAML).")
        return
    if not disparados:
        print(f"✅ {len(avisos)} regra(s) avaliada(s), nenhuma disparada.")
        return
    for aviso in disparados:
        print(aviso.get("texto_whatsapp") or aviso)
        print("---")
    print("Nada foi enviado: copie o texto ou aprove o envio no canal.")


def cmd_historico(alvo: str) -> None:
    """Compara a última rodada com a anterior (item 5)."""
    import json
    raiz = raiz_do_lake()
    caminho = raiz / CONTROLE / f"historico_rodadas_{alvo}.jsonl"
    if not caminho.exists():
        print("Sem histórico de rodadas ainda: rode o projeto uma vez "
              "(python lake.py rodar " + alvo + ").")
        return
    linhas = [json.loads(l) for l in
              caminho.read_text(encoding="utf-8").splitlines() if l.strip()]
    ultima = linhas[-1]
    comparacao = ultima.get("comparacao") or {}
    print(f"Rodadas registradas: {len(linhas)}; última em "
          f"{ultima.get('registrado_em')}")
    if not comparacao.get("comparado"):
        print(comparacao.get("motivo_ausencia") or "sem comparação")
        return
    if not comparacao.get("avisar"):
        print("✅ Nenhuma variação relevante contra a rodada anterior "
              f"(limiar {comparacao.get('limiar_percentual')}%).")
        return
    for mudanca in comparacao.get("relevantes") or []:
        print(f"⚠️ {mudanca['metrica']}: {mudanca['antes']} → "
              f"{mudanca['agora']} "
              f"({mudanca.get('variacao_pct')}%)")


def cmd_api_gold(alvo: str, porta: int = 8765) -> None:
    """API de leitura da camada gold (item 6; não é painel vivo)."""
    import json
    from http.server import BaseHTTPRequestHandler
    from urllib.parse import parse_qs, urlparse

    import hashlib
    import os

    from motor.plataforma import LimitadorTaxa
    from motor_lake.funcionalidades import atender_api_gold, erro_api
    raiz = raiz_do_lake()
    projetos = cfg.carregar()
    if alvo not in projetos:
        raise SystemExit(f"❌ Projeto '{alvo}' não existe. "
                         f"Projetos: {', '.join(projetos)}")
    projeto = projetos[alvo]
    metricas = _ler_json_gold(raiz, alvo, "_metricas_semanticas.json", {})
    relatorios = {}
    pasta = raiz / GOLD / alvo / "_painel"
    if pasta.exists():
        for arquivo in sorted(pasta.glob("*.json")):
            if not arquivo.name.startswith("_"):
                relatorios[arquivo.stem] = json.loads(
                    arquivo.read_text(encoding="utf-8"))

    # Rate limit por IP+impressão do token (nunca o token cru na chave):
    # teto configurável no .env, padrão 60/min; estourou = 429.
    try:
        limite_minuto = int(os.getenv("API_GOLD_RATE_LIMIT_POR_MINUTO", "60"))
    except ValueError:
        raise SystemExit("❌ API_GOLD_RATE_LIMIT_POR_MINUTO precisa ser "
                         "inteiro >= 1 no .env")
    if limite_minuto < 1:
        raise SystemExit("❌ API_GOLD_RATE_LIMIT_POR_MINUTO precisa ser "
                         "inteiro >= 1 no .env")
    limitador = LimitadorTaxa(limite=limite_minuto, janela_segundos=60.0)

    class Manipulador(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - nome da stdlib
            url = urlparse(self.path)
            parametros = {k: v[0] for k, v in parse_qs(url.query).items()}
            autorizacao = self.headers.get("Authorization", "")
            impressao = hashlib.sha256(autorizacao.encode()).hexdigest()[:16]
            permitido, retry = limitador.permitir(
                f"{self.client_address[0]}|{impressao}")
            if permitido:
                status, corpo = atender_api_gold(
                    projeto, caminho=url.path, parametros=parametros,
                    cabecalho_autorizacao=autorizacao,
                    metricas=metricas, relatorios=relatorios)
            else:
                status, corpo = 429, erro_api(
                    "rate_limit", "muitas requisições; aguarde e tente "
                    "de novo", 429)
            dados = json.dumps(corpo, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(dados)))
            if status == 429:
                self.send_header("Retry-After", str(retry))
            self.end_headers()
            self.wfile.write(dados)

        def log_message(self, *args):  # sem log com token/URL sensível
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", porta), Manipulador)
    print(f"🔌 API gold de '{alvo}' em http://127.0.0.1:{porta}/metricas "
          "(token Bearer do .env; Ctrl+C encerra)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nAPI encerrada.")


def _banco_uap(raiz):
    from motor_lake.uap import abrir_banco
    return abrir_banco(raiz / CONTROLE / "uap_historico.sqlite3")


def cmd_demanda(texto: str, projeto: str = "demanda") -> None:
    """Orquestrador UAP: classifica, planeja e registra (itens 1,2,4,5)."""
    import json

    from motor_lake.uap import (avaliar_confiabilidade, fechar_execucao,
                                interpretar_demanda, novo_contexto,
                                registrar_contexto)
    raiz = raiz_do_lake()
    plano = interpretar_demanda(texto)
    ctx = novo_contexto(projeto, plano["natureza"])
    con = _banco_uap(raiz)
    registrar_contexto(con, ctx, demanda=texto, plano=plano)
    confiabilidade = avaliar_confiabilidade([
        {"nome": "demanda interpretada", "critico": True, "aprovado": True},
        {"nome": "pendências confirmadas", "critico": False,
         "aprovado": not plano["pendencias"],
         "pendente": bool(plano["pendencias"])},
    ])
    fechar_execucao(con, ctx, confiabilidade)
    print(json.dumps({"contexto": ctx, "plano": plano,
                      "confiabilidade": confiabilidade},
                     ensure_ascii=False, indent=2))


def cmd_interface_uap() -> None:
    """Interface de produto offline (item 9)."""
    from motor_lake.uap import consultar_historico, gerar_interface
    raiz = raiz_do_lake()
    con = _banco_uap(raiz)
    destino = gerar_interface(consultar_historico(con),
                              raiz / PAINEL / "gestao" / "index.html")
    print(f"🧭 Interface de gestão: {destino}")


def cmd_casos_referencia() -> None:
    from motor_lake.uap import executar_casos_referencia
    resultado = executar_casos_referencia()
    for caso in resultado["casos"]:
        marca = "✅" if caso["aprovado"] else "❌"
        print(f"{marca} {caso['nome']}: esperado {caso['esperado']}, "
              f"obtido {caso['obtido']}")
    if not resultado["todos_aprovados"]:
        raise SystemExit(1)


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
    p_ver = sub.add_parser("versoes", help="Lista as fotos do espelho na nuvem de um projeto")
    p_ver.add_argument("projeto")
    p_res = sub.add_parser("restaurar", help="Volta o espelho para uma foto anterior, com auditoria (time travel declarado)")
    p_res.add_argument("projeto")
    p_res.add_argument("versao")
    p_res.add_argument("--motivo", default="", help="Por que voltar (obrigatório se exigir_motivo)")
    p_srv = sub.add_parser("servir", help="Abre o servidor local dos painéis")
    p_srv.add_argument("--porta", type=int, default=8080)
    p_ale = sub.add_parser("alertas", help="Mostra alertas de negócio disparados (não envia nada)")
    p_ale.add_argument("projeto")
    p_his = sub.add_parser("historico", help="Compara a última rodada com a anterior")
    p_his.add_argument("projeto")
    p_api = sub.add_parser("api-gold", help="API de leitura da camada gold com token")
    p_api.add_argument("projeto")
    p_api.add_argument("--porta", type=int, default=8765)
    p_dem = sub.add_parser("demanda", help="Interpreta demanda, planeja e registra (UAP)")
    p_dem.add_argument("texto")
    p_dem.add_argument("--projeto", default="demanda")
    sub.add_parser("gestao", help="Gera interface de gestão de projetos (UAP)")
    sub.add_parser("casos-referencia", help="Roda casos com resultado conhecido (UAP)")
    args = p.parse_args()
    try:
        if args.cmd == "validar":
            cmd_validar()
        elif args.cmd == "descobrir":
            cmd_descobrir()
        elif args.cmd == "rodar":
            cmd_rodar(args.projeto)
        elif args.cmd == "painel":
            cmd_painel(args.projeto)
        elif args.cmd == "versoes":
            cmd_versoes(args.projeto)
        elif args.cmd == "restaurar":
            cmd_restaurar(args.projeto, args.versao, args.motivo)
        elif args.cmd == "servir":
            cmd_servir(args.porta)
        elif args.cmd == "alertas":
            cmd_alertas(args.projeto)
        elif args.cmd == "historico":
            cmd_historico(args.projeto)
        elif args.cmd == "api-gold":
            cmd_api_gold(args.projeto, args.porta)
        elif args.cmd == "demanda":
            cmd_demanda(args.texto, args.projeto)
        elif args.cmd == "gestao":
            cmd_interface_uap()
        elif args.cmd == "casos-referencia":
            cmd_casos_referencia()
    except (KeyError, ValueError, FileNotFoundError) as erro:
        # Erro esperado de uso/configuração: mensagem simples, sem
        # traceback cru para quem só seguiu a documentação.
        mensagem = erro.args[0] if erro.args else str(erro)
        raise SystemExit(f"❌ {mensagem}") from erro


if __name__ == "__main__":
    main()
