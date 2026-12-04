import io
from datetime import date
from pathlib import Path

from dashboard import destaques_frota, resumo_confiabilidade
from mensagem_saidas.leitura import ler_exportacao_ss
from tests.helpers_web import cliente_logado, token

FIX = Path(__file__).parent / "fixtures" / "ss"
D1, D2 = FIX / "historico_2026-11-26.csv", FIX / "historico_completo_2026-11-27.csv"


def test_destaques_da_frota_27_11():
    d = destaques_frota(ler_exportacao_ss(str(D2)))
    assert d["veiculos"] == 8 and round(d["km_total"]) == 1053
    assert d["amarela"] == 246 and d["vermelha"] == 0
    assert d["pico"]["placa"] == "PLA-0A02" and d["pico"]["velocidade"] == 124
    assert d["lider"]["placa"] == "PLA-0A02" and d["lider"]["pct_excessos"] == 52
    assert [t["placa"] for t in d["atencao"]][0] == "PLA-0A02" and len(d["atencao"]) <= 5
    assert d["gps_sem_atualizar"] == ["PLA-0A06"]
    assert "8 veículos" in d["frase"] and "124 km/h" in d["frase"]


def test_destaques_sem_coordenadas_nao_mostra_km():
    d = destaques_frota(ler_exportacao_ss(str(D1)))
    assert d["km_total"] is None and "rodaram" not in d["frase"]


def test_resumo_confiabilidade():
    hist = [{"data": date(2026, 11, 27), "n_placas": 8, "n_editadas": 1},
            {"data": date(2026, 11, 26), "n_placas": 8, "n_editadas": 0}]
    sup = [{"data": date(2026, 11, 30), "n_placas": 16, "n_editadas": 1}]
    r = resumo_confiabilidade(hist, sup)
    assert r["dias"] == 3 and r["linhas"] == 32 and r["sem_correcao"] == 30 and r["pct"] == 94
    assert r["minutos_economizados"] == 90
    assert [b["data"] for b in r["por_dia"]] == [date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30)]
    assert resumo_confiabilidade([], [])["pct"] is None


def _enviar(c, url, campo, arquivo, pagina):
    return c.post(url, data={"csrf_token": token(c, pagina), campo: (io.BytesIO(Path(arquivo).read_bytes()), Path(arquivo).name)},
                  content_type="multipart/form-data")


def test_dashboard_responde_e_tem_exportar_pdf():
    c = cliente_logado()
    html = c.get("/dashboard").get_data(as_text=True)
    assert "Dashboard" in html and "Exportar PDF" in html and "window.print()" in html


def test_outra_planilha_so_no_dashboard():
    c = cliente_logado()
    _enviar(c, "/", "arquivo", D1, "/")                               # análise com 26/11
    r = _enviar(c, "/dashboard", "arquivo_dashboard", D2, "/dashboard")  # dashboard com 27/11
    assert r.status_code == 302
    html = c.get("/dashboard").get_data(as_text=True)
    assert '<div class="medio">124 km/h</div>' in html                # destaques de 27/11
    assert "26/11/2026" in c.get("/?aba=mensagem").get_data(as_text=True)  # análise intacta
    c.post("/dashboard", data={"csrf_token": token(c, "/dashboard"), "acao": "usar_analise"})
    assert '<div class="medio">124 km/h</div>' not in c.get("/dashboard").get_data(as_text=True)


def test_menu_tem_dashboard():
    assert 'href="/dashboard"' in cliente_logado().get("/pois").get_data(as_text=True)


def test_semana_e_relatorio_semanal():
    from datetime import date, timedelta
    import banco
    from dashboard import resumo_semana
    hoje = date.today()
    base = {"tipo": "carretas", "pico": 100.0, "excesso_min": 5, "faixas": 0, "km": 100.0, "mov_min": 300, "motivo": ""}
    for i, (valor, nivel, saida) in enumerate([(0.2, "baixa", "05:40"), (0.3, "baixa", "05:45"), (0.25, "baixa", "05:42"), (0.7, "alta", "08:10")]):
        dia = hoje - timedelta(days=3 - i)
        banco.salvar_metricas_dia(dia, [{**base, "placa": "SEM-1A11", "atencao": valor, "nivel": nivel,
                                         "saida": f"{dia.isoformat()}T{saida}"}])
    s = resumo_semana(banco.metricas_desde(hoje - timedelta(days=6)))
    linha = next(l for l in s["placas"] if l["placa"] == "SEM-1A11")
    assert linha["tendencia"] == "subindo" and len([c for c in linha["celulas"] if c]) == 4
    fora = next(f for f in s["fora_do_costume"] if f["placa"] == "SEM-1A11")
    assert fora["hoje"] == "08:10" and fora["costume"] == "05:42"
    c = cliente_logado()
    html = c.get("/dashboard").get_data(as_text=True)
    assert "SEM-1A11" in html and "Saídas fora do costume" in html and "Relatório semanal" in html
    rel = c.get("/dashboard/semanal").get_data(as_text=True)
    assert "Relatório semanal" in rel and "SEM-1A11" in rel and "▲ subindo" in rel


def test_envio_da_planilha_guarda_numeros_do_dia():
    import banco
    from datetime import date
    c = cliente_logado()
    _enviar(c, "/", "arquivo", D2, "/")
    placas = {m["placa"] for m in banco.metricas_desde(date(2026, 11, 27)) if m["data"] == "2026-11-27"}
    assert "PLA-0A02" in placas



def test_planilha_de_varios_dias_vira_um_registro_por_dia():
    import pandas as pd
    from dashboard import metricas_por_dia
    from mensagem_saidas import unidades
    from mensagem_saidas.leitura import ler_exportacao_ss
    df = ler_exportacao_ss(str(D2))
    outro = df.copy()
    outro["data_hora"] = outro["data_hora"] + pd.Timedelta(days=1)          # o mesmo dia repetido no dia seguinte
    dias = metricas_por_dia(pd.concat([df, outro]), unidades.locais_atuais()[0], "carretas")
    assert len(dias) == 2
    um, dois = (next(m for m in d if m["placa"] == "PLA-0A02") for d in dias.values())
    assert um["km"] == dois["km"] and um["excesso_min"] == dois["excesso_min"]   # cada dia com os seus números, não somados


def test_relatorio_separa_carretas_e_supervisores():
    from dashboard import resumo_relatorio
    base = {"pico": 100.0, "excesso_min": 2, "faixas": 0, "km": 50.0, "mov_min": 60, "atencao": 0.3, "nivel": "baixa",
            "motivo": "", "saida": None, "episodios": 1, "maior_excesso": None, "sem_poi": 0, "paradas_sem_poi": None}
    metricas = [{**base, "data": "2026-12-01", "placa": "CAR-1A11", "tipo": "carretas", "limite": 95},
                {**base, "data": "2026-12-01", "placa": "SUP-1A11", "tipo": "carretas", "limite": 95},
                {**base, "data": "2026-12-01", "placa": "SUP-2A22", "tipo": "carretas", "limite": 110}]
    r = resumo_relatorio(metricas, vinculados={"SUP-1A11"})
    grupos = {g["nome"]: [p["placa"] for p in g["placas"]] for g in r["grupos"]}
    assert grupos == {"Carretas": ["CAR-1A11"], "Carros dos supervisores": ["SUP-1A11", "SUP-2A22"]}


def test_relatorio_semanal_escolhe_placas_e_compara_com_a_semana_anterior():
    from datetime import date, timedelta
    import banco
    from dashboard import comparar_semanas
    hoje = date.today()
    base = {"tipo": "carretas", "pico": 110.0, "faixas": 0, "mov_min": 300, "motivo": "", "atencao": .7, "nivel": "alta", "episodios": 2}
    banco.salvar_metricas_dia(hoje, [{**base, "placa": "SEL-1A11", "km": 300.0, "excesso_min": 20},
                                     {**base, "placa": "SEL-2B22", "km": 200.0, "excesso_min": 0, "episodios": 0, "pico": 80.0, "atencao": 0.0, "nivel": "baixa"}])
    banco.salvar_metricas_dia(hoje - timedelta(days=7), [{**base, "placa": "SEL-1A11", "km": 100.0, "excesso_min": 10}])
    c = cliente_logado()
    so_uma = c.get("/dashboard/semanal?placa=SEL-1A11").get_data(as_text=True)
    assert 'value="SEL-2B22" data-ocorrencia="0"' in so_uma                  # continua no seletor, desmarcada
    assert "<td class=\"placa\">SEL-2B22</td>" not in so_uma and "<td class=\"placa\">SEL-1A11</td>" in so_uma
    assert "vs semana anterior" in so_uma
    assert "<td class=\"placa\">SEL-2B22</td>" in c.get("/dashboard/semanal").get_data(as_text=True)   # sem escolha: todas
    v = comparar_semanas({"km": 300, "episodios": 2, "excesso_min": 20}, {"km": 100, "episodios": 2, "excesso_min": 10})
    assert v["km"]["pct"] == 200 and v["episodios"]["igual"] and v["excesso_min"]["subiu"]


def test_tempo_parado_com_motor_ligado_vai_para_o_relatorio():
    from datetime import date
    import banco
    from dashboard import metricas_da_planilha, resumo_relatorio
    from mensagem_saidas import unidades
    from mensagem_saidas.leitura import ler_exportacao_ss
    df = ler_exportacao_ss(str(D2))
    linhas = {m["placa"]: m for m in metricas_da_planilha(df, unidades.locais_atuais()[0], "carretas")}
    assert linhas["PLA-0A02"]["motor_min"] == 40
    banco.salvar_metricas_dia(date(2020, 1, 6), [{**linhas["PLA-0A02"], "placa": "MOT-1A11"}])
    salvo = next(m for m in banco.metricas_desde(date(2020, 1, 6)) if m["placa"] == "MOT-1A11")
    assert salvo["motor_min"] == 40
    t = resumo_relatorio([salvo])["totais"]
    assert t["motor_min"] == 40 and t["motor_max"]["placa"] == "MOT-1A11"
