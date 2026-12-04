import io
import uuid
from pathlib import Path


import banco
from analise import formatar_linha_resumo
from mensagem_saidas.leitura import ler_exportacao_ss
from mensagem_saidas.painel import painel_frota, painel_placa, tipo_evento
from tests.helpers_web import cliente_logado, token

FIX = Path(__file__).parent / "fixtures" / "ss"
D1, D2 = FIX / "historico_2026-11-26.csv", FIX / "historico_completo_2026-11-27.csv"


# ------------------------------------------------------------ painel
def test_tipo_evento():
    assert tipo_evento("FAIXA AMARELA") == "amarela"
    assert tipo_evento("FAIXA VERMELHA") == "vermelha"
    assert tipo_evento("EXCESSO VELOCIDADE NO SECO") == "excesso_inicio"
    assert tipo_evento("RETORNOU VELOCIDADE MÁXIMA NO SECO") == "excesso_fim"
    assert tipo_evento("FURTO DE COMBUSTIVEL DETECTADO") == "alerta"
    assert tipo_evento("TRACKING") is None


def test_painel_frota_tem_uma_linha_por_placa_com_os_numeros():
    df = ler_exportacao_ss(str(D2))
    frota = painel_frota(df)
    assert [l["placa"] for l in frota] == sorted(df.placa.unique())
    hdi = next(l for l in frota if l["placa"] == "PLA-0A02")
    assert hdi["vel_max"] == df[df.placa == "PLA-0A02"].velocidade_kmh.max()
    assert hdi["n_amarela"] == int(((df.placa == "PLA-0A02") & (df.evento == "FAIXA AMARELA")).sum())
    assert hdi["km"] > 100  # Cláudio → Uberlândia


def test_painel_placa_pico_eventos_e_links():
    df = ler_exportacao_ss(str(D2))
    p = painel_placa(df, "PLA-0A02")
    regs = df[df.placa == "PLA-0A02"]
    assert p["pico"]["velocidade"] == regs.velocidade_kmh.max()
    assert p["pico"]["link"].startswith("https://www.google.com/maps/search/?api=1&query=-")
    assert len(p["serie"]) == len(regs)
    tipos = {e["tipo"] for e in p["eventos"]}
    assert "amarela" in tipos and "excesso" in tipos
    excesso = next(e for e in p["eventos"] if e["tipo"] == "excesso")
    assert excesso["velocidade"] >= 90 and excesso["duracao_s"] >= 0
    assert p["contagens"]["amarela"] == int((regs.evento == "FAIXA AMARELA").sum())


def test_painel_sem_coordenadas_usa_endereco_no_link():
    df = ler_exportacao_ss(str(D1))
    p = painel_placa(df, "PLA-0A02")
    assert "query=" in p["pico"]["link"] and "Minas" in p["pico"]["link"].replace("+", " ").replace("%20", " ")
    assert p["km"] is None


def test_painel_placa_traz_indicadores_de_conducao():
    df = ler_exportacao_ss(str(D2))
    c = painel_placa(df, "PLA-0A02")["conducao"]
    assert c["episodios"] and all(ep["pico"] >= 90 for ep in c["episodios"])
    assert any("MATRIZ" in v["nome"] for v in c["visitas"])
    assert all(v["permanencia_segundos"] >= 180 for v in c["visitas"])  # passagens rápidas ficam de fora
    assert round(sum(d["percentual"] for d in c["distribuicao"])) == 100
    assert c["parado_ignicao"]
    frota = painel_frota(df)
    assert next(l for l in frota if l["placa"] == "PLA-0A02")["parado_ignicao"] == c["parado_ignicao"]


def _enviar(c, arquivo):
    return c.post("/", data={"csrf_token": token(c, "/"), "arquivo": (io.BytesIO(Path(arquivo).read_bytes()), Path(arquivo).name)},
                  content_type="multipart/form-data")


def test_aba_painel_responde_para_frota_e_placa():
    c = cliente_logado()
    _enviar(c, D2)
    frota = c.get("/?aba=painel").get_data(as_text=True)
    assert "Painel da viagem" in frota and "PLA-0A02" in frota
    placa = c.get("/?aba=painel&placa=PLA-0A02").get_data(as_text=True)
    assert "Velocidade máxima" in placa and "dadosPainel" in placa
    assert "Episódios de excesso" in placa and "Passagens por POIs" in placa and "Distribuição de velocidade" in placa


# ------------------------------------------------------------ supervisores
def test_cadastro_e_troca_de_vinculo():
    a = banco.salvar_supervisor(f"Leandro {uuid.uuid4().hex[:4]}")
    b = banco.salvar_supervisor(f"Marcos {uuid.uuid4().hex[:4]}")
    placa = f"T{uuid.uuid4().hex[:3].upper()}-1A11"
    banco.vincular_placa(placa.lower(), a)
    assert banco.nomes_por_placa()[placa].startswith("Leandro")
    banco.vincular_placa(placa, b)                       # troca de supervisor
    assert banco.nomes_por_placa()[placa].startswith("Marcos")
    assert placa in next(s for s in banco.listar_supervisores() if s["id"] == b)["placas"]
    banco.desvincular_placa(placa)
    assert placa not in banco.nomes_por_placa()
    banco.excluir_supervisor(a)
    assert all(s["id"] != a for s in banco.listar_supervisores())


def test_tela_de_supervisores():
    c = cliente_logado()
    nome = f"Supervisor {uuid.uuid4().hex[:4]}"
    r = c.post("/supervisores", data={"csrf_token": token(c, "/supervisores"), "acao": "novo_supervisor", "nome": nome})
    assert r.status_code == 302
    sid = next(s["id"] for s in banco.listar_supervisores() if s["nome"] == nome)
    c.post("/supervisores", data={"csrf_token": token(c, "/supervisores"), "acao": "vincular", "placa": "UJH-7898", "supervisor_id": sid})
    html = c.get("/supervisores").get_data(as_text=True)
    assert nome in html and "UJH-7898" in html and "Supervisores" in html


# ------------------------------------------------------------ relatório dos supervisores
def test_residencia_com_nome_do_vinculo():
    assert formatar_linha_resumo("UJH-7898", "Está em Residência do Leandro em Cláudio MG desde 05:00.", "Leandro") == \
        "UJH-7898 Leandro: Está na residência."
    assert formatar_linha_resumo("UJH-7898", "Chegou no Residência do Leandro às 22:00 e saiu às 05:12.", "Leandro") == \
        "UJH-7898 Leandro: Saída da residência as 05:12."


def test_relatorio_dos_supervisores_aparece_para_planilha_da_ss_e_usa_vinculo():
    sid = banco.salvar_supervisor("Fulano Vinculado")
    banco.vincular_placa("PLA-0A01", sid)
    c = cliente_logado()
    _enviar(c, D2)
    html = c.get("/?aba=supervisores").get_data(as_text=True)
    assert "Relatório dos supervisores" in html and "PLA-0A01 Fulano Vinculado" in html
    banco.desvincular_placa("PLA-0A01")


def test_gps_travado_e_sinalizado():
    df = ler_exportacao_ss(str(D2))
    frota = {l["placa"]: l for l in painel_frota(df)}
    assert frota["PLA-0A06"]["gps_sem_atualizar"] is True     # andou 37 min com a mesma coordenada
    assert frota["PLA-0A02"]["gps_sem_atualizar"] is False


# ------------------------------------------------------------ perguntas
def test_perguntas_respondem_com_os_dados_sem_ia():
    from mensagem_saidas import perguntas
    df = ler_exportacao_ss(str(D2))
    regs = df[df.placa == "PLA-0A02"].sort_values("data_hora")
    p = painel_placa(df, "PLA-0A02")
    r = perguntas.responder("Qual foi a velocidade máxima?", p, regs)
    assert r["origem"] == "dados" and str(int(p["pico"]["velocidade"])) in r["resposta"]
    assert "episódio" in perguntas.responder("quantos excessos teve?", p, regs)["resposta"]
    assert "MATRIZ" in perguntas.responder("Por quais POIs passou?", p, regs)["resposta"]
    assert "motor ligado" in perguntas.responder("ficou parado com motor ligado?", p, regs)["resposta"]
    assert perguntas.responder("qual a capital da França?", p, regs)["resposta"] == perguntas.FORA_DO_ESCOPO


def test_rota_perguntar():
    c = cliente_logado()
    _enviar(c, D2)
    html = c.get("/?aba=painel&placa=PLA-0A02").get_data(as_text=True)
    assert "Pergunte sobre a viagem" in html and "Sugestões da IA" not in html
    cab = {"X-CSRF-Token": token(c, "/")}
    r = c.post("/painel/perguntar", json={"placa": "PLA-0A02", "pergunta": "Quantos km rodou?"}, headers=cab)
    assert r.status_code == 200 and "km" in r.get_json()["resposta"]
    assert c.post("/painel/perguntar", json={"placa": "XXX-0000", "pergunta": "km?"}, headers=cab).status_code == 400
    assert c.post("/painel/perguntar", json={"placa": "PLA-0A02", "pergunta": "km?"}).status_code == 303  # sem CSRF


# ------------------------------------------------------------ limite de velocidade por veículo
def test_excesso_so_acima_de_95_para_carretas_e_110_para_supervisores():
    import pandas as pd
    from mensagem_saidas.painel import episodios_excesso, limite_velocidade

    def regs(velocidades, categoria):
        base = pd.Timestamp("2026-12-01 05:00")
        return pd.DataFrame([{"placa": "TST-9A99", "data_hora": base + pd.Timedelta(minutes=i), "velocidade_kmh": v,
                              "categoria": categoria, "lat": None, "lon": None, "endereco": "", "cidade": "", "uf": "",
                              "poi_ss": None, "poi_ss_dist_m": None, "evento": "TRACKING"} for i, v in enumerate(velocidades)])
    carreta = regs([90, 95, 95, 95, 90], "Carreta")
    assert limite_velocidade(carreta) == 95 and episodios_excesso(carreta) == []          # 95 é o limite, não excesso
    assert len(episodios_excesso(regs([90, 96, 94, 97, 90], "Pesados"))) == 1             # oscilação = um episódio
    carro = regs([100, 108, 110, 109, 100], "Passeio")
    assert limite_velocidade(carro) == 110 and episodios_excesso(carro) == []
    assert episodios_excesso(regs([100, 111, 112, 100], "Pickup"))[0]["velocidade"] == 112


def test_sem_categoria_usa_o_vinculo_de_supervisor():
    import pandas as pd
    from mensagem_saidas.painel import limite_velocidade
    placa = f"V{uuid.uuid4().hex[:3].upper()}-1A11"
    df = pd.DataFrame([{"placa": placa, "categoria": "", "data_hora": pd.Timestamp("2026-12-01"), "velocidade_kmh": 100}])
    assert limite_velocidade(df) == 95
    banco.vincular_placa(placa, banco.salvar_supervisor(f"Lim {uuid.uuid4().hex[:4]}"))
    assert limite_velocidade(df) == 110


def test_painel_usa_episodios_pela_velocidade():
    df = ler_exportacao_ss(str(D2))
    p = painel_placa(df, "PLA-0A02")
    assert p["limite"] == 95
    assert all(e["pico"] > 95 for e in p["conducao"]["episodios"])
    assert any("acima de 95 km/h" in t for t in p["conducao"]["pontos_atencao"])
