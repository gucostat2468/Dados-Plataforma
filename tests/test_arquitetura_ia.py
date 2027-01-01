from motor_lake.ia import OrcamentoIA, escolher_perfil, pasta_entrega

def test_perfil_sem_chave_cai_para_local():
    p = escolher_perfil("codigo_agente", {"IA_FALLBACK_LOCAL":"true","OLLAMA_MODELO_PADRAO":"qwen3:1.7b"})
    assert p["provedor"] == "ollama" and p["fallback_de"] == "deepseek"

def test_perfil_com_chave_usa_api():
    p = escolher_perfil("extracao_volume", {"QWEN_API_KEY":"x","QWEN_MODELO_BARATO":"qwen3.7-flash"})
    assert p["provedor"] == "qwen" and p["chave_configurada"]

def test_teto_bloqueia():
    assert not OrcamentoIA(teto_execucao_usd=0.10).autorizar(0.20)["autorizado"]
    assert OrcamentoIA().autorizar(0.05)["autorizado"]

def test_entrega_fora_do_repo():
    assert pasta_entrega("loja","2026-12-31_v1",{"ENTREGAS_DIR":"C:/Entregas"}) == "C:/Entregas/loja/2026-12-31_v1"
