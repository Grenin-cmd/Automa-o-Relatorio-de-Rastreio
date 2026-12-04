"""Importação da base de POIs no formato exportado pela SS (cabeçalho com uma coluna a
menos: o raio vem sem nome) — dados inventados."""
import io

from werkzeug.datastructures import FileStorage

import banco
from analise import parse_poi_dataframe
from arquivos import carregar_arquivo
from tests.helpers_web import cliente_logado, token

CSV = ("Local; Grupo; Categoria; Latitude; Longitude; Data Adição; Último usuário a alterar; \r\n"
       "POSTO TESTE A;GRUPO X;Ponto de interesse;-19.839907;-43.954329;26/07/2022 10:58;Fulano;50;\r\n"
       "(103646)\tPADARIA TESTE;GRUPO X;Ponto de interesse;-18.594697;-46.504876;29/09/2026 16:26;--;3000;\r\n"
       "CLIENTE \"B;GRUPO X;Ponto de interesse;-21,126925;-42,384458;14/10/2026 14:56;--;35;\r\n").encode("cp1252")


def test_le_formato_da_ss_com_raio_sem_nome():
    pois = parse_poi_dataframe(carregar_arquivo(FileStorage(stream=io.BytesIO(CSV), filename="Motoristas.csv")))
    assert [p["nome"] for p in pois] == ["POSTO TESTE A", "(103646) PADARIA TESTE", 'CLIENTE "B']
    assert [p["raio_metros"] for p in pois] == [50.0, 3000.0, 35.0]
    assert pois[2]["latitude"] == -21.126925                      # vírgula decimal também
    assert pois[0]["tipo"] == "Ponto de interesse"


def test_importar_pela_tela():
    c = cliente_logado()
    r = c.post("/", data={"csrf_token": token(c, "/pois"), "action": "import_pois",
                          "arquivo_pois": (io.BytesIO(CSV), "Motoristas.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "3 POI(s) importado(s)" in r.get_data(as_text=True)
    assert {p["nome"] for p in banco.get_saved_pois()} >= {"POSTO TESTE A", "(103646) PADARIA TESTE"}


def test_reimportar_mantem_os_mesmos_ids():
    ler = lambda: parse_poi_dataframe(carregar_arquivo(FileStorage(stream=io.BytesIO(CSV), filename="Motoristas.csv")))
    assert [p["id"] for p in ler()] == [p["id"] for p in ler()]
