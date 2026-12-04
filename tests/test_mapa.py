"""Mapa do dia (substitui a lista de Paradas sem POI)."""
import io
from datetime import date
from pathlib import Path

from mensagem_saidas import unidades
from mensagem_saidas.leitura import ler_exportacao_ss
from mensagem_saidas.mapa import dados_mapa, links
from tests.helpers_web import cliente_logado, token

FIX = Path(__file__).parent / "fixtures" / "ss"


def test_dados_do_mapa():
    df = ler_exportacao_ss(str(FIX / "historico_completo_2026-11-27.csv"))
    d = dados_mapa(df, unidades.locais_atuais()[0], {}, date(2026, 11, 27))
    assert len(d["placas"]) == 8
    hdi = next(p for p in d["placas"] if p["placa"] == "PLA-0A02")
    assert 50 < len(hdi["trajeto"]) <= 402 and hdi["excessos"] and hdi["painel"].endswith("PLA-0A02")
    parada = hdi["paradas"][0]
    assert parada["nome"] == "Matriz" and parada["motivo"] and parada["maps"].startswith("https://www.google.com/maps")
    assert d["sem_poi"] == []                       # nesse dia as paradas longas estão todas em POI/locais conhecidos


def test_parada_sem_poi_entra_na_lista():
    import pandas as pd
    base = pd.Timestamp("2026-12-01 05:00")
    linhas = [{"placa": "TST-1A11", "data_hora": base + pd.Timedelta(minutes=i), "velocidade_kmh": v, "ignicao": None,
               "evento": "TRACKING", "poi_ss": None, "poi_ss_dist_m": None, "endereco": "Rua X - Cidade Teste - Minas Gerais - Brasil",
               "cidade": "Cidade Teste", "uf": "MG", "lat": -20.0 + (0 if v == 0 else i * 0.001), "lon": -45.0}
              for i, v in enumerate([60] * 3 + [0] * 25 + [60] * 3)]
    d = dados_mapa(pd.DataFrame(linhas), [], {}, date(2026, 12, 1))
    assert len(d["sem_poi"]) == 1 and d["sem_poi"][0]["duracao_min"] >= 20 and d["sem_poi"][0]["nome"] == "Sem POI"


def test_links():
    assert "map_action=pano" in links(-20.1, -44.2)["streetview"]


def test_aba_mapa_e_endereco_antigo():
    c = cliente_logado()
    f = FIX / "historico_completo_2026-11-27.csv"
    c.post("/", data={"csrf_token": token(c, "/"), "arquivo": (io.BytesIO(f.read_bytes()), f.name)}, content_type="multipart/form-data")
    html = c.get("/?aba=mapa").get_data(as_text=True)
    assert "Mapa do dia" in html and "dadosMapa" in html and "vendor/leaflet/leaflet.js" in html
    assert "dadosMapa" in c.get("/?aba=paradas").get_data(as_text=True)      # link antigo cai no mapa
    assert c.get("/static/vendor/leaflet/leaflet.js").status_code == 200
