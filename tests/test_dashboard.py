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
    assert d["lider"]["placa"] == "PLA-0A02" and d["lider"]["pct_excessos"] == 58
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
    assert "124 km/h" in html                                         # destaques de 27/11
    assert "26/11/2026" in c.get("/?aba=mensagem").get_data(as_text=True)  # análise intacta
    c.post("/dashboard", data={"csrf_token": token(c, "/dashboard"), "acao": "usar_analise"})
    assert "124 km/h" not in c.get("/dashboard").get_data(as_text=True)


def test_menu_tem_dashboard():
    assert 'href="/dashboard"' in cliente_logado().get("/pois").get_data(as_text=True)
