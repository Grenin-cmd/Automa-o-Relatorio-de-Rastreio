"""Supervisores fora de casa (dia 01/12, planilha anonimizada): residência aprendida pelo
POI "Residência ..." da SS, hotel lembrado das edições e avisos de planilha incompleta."""
from pathlib import Path

import banco
from mensagem_saidas import unidades
from mensagem_saidas.leitura import ler_exportacao_ss
from mensagem_saidas.supervisores import extrair_hotel, montar_mensagem_supervisores, residencias_da_planilha
from tests.helpers_web import cliente_logado, post

FIX = Path(__file__).parent / "fixtures" / "ss"
DIA = FIX / "supervisores_2026-12-01.csv"
VINCULOS = {f"SPV-{i:02d}B{i:02d}": f"Supervisor {i:02d}" for i in (2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15, 16, 17, 18)}
# Onde cada um mora, como o sistema aprendeu em planilhas anteriores (só a cidade: o 30/11 não tinha coordenadas).
CASAS = {"SPV-02B02": {"cidade": "Uberaba", "uf": "MG"}, "SPV-11B11": {"cidade": "Uberlândia", "uf": "MG"},
         "SPV-15B15": {"cidade": "Divinópolis", "uf": "MG"}, "SPV-03B03": {"cidade": "Patos de Minas", "uf": "MG"}}


def _res(hoteis=None, casas=CASAS):
    return montar_mensagem_supervisores(ler_exportacao_ss(str(DIA)), VINCULOS, unidades.locais_atuais()[0], casas, hoteis)


def test_linhas_que_batem_com_a_mensagem_enviada():
    linhas = _res().linhas
    assert linhas["SPV-03B03"] == "Saída da residência as 06:19."
    assert linhas["SPV-04B04"] == "Saída da residência as 06:06."
    assert linhas["SPV-05B05"] == "Saída do Hotel Real Palace em Santa Rita do Sapucaí MG as 06:53."
    assert linhas["SPV-07B07"] == "Saída da residência as 06:32."
    assert linhas["SPV-14B14"] == "Saída da residência as 06:53."
    assert linhas["SPV-16B16"] == "Saída da residência as 06:09."
    assert linhas["SPV-17B17"] == "Saída da residência as 06:56."
    assert linhas["SPV-10B10"] == linhas["SPV-12B12"] == "Está na residência."


def test_registro_unico_em_outro_lugar_e_salto_de_gps():
    res = _res()
    assert res.linhas["SPV-06B06"] == "Está na residência."          # 06:14 único registro no atacarejo
    assert "06:14" in res.alertas["SPV-06B06"] and "GPS" in res.alertas["SPV-06B06"]


def test_longe_da_residencia_diz_a_cidade_e_avisa():
    res = _res()
    assert res.linhas["SPV-11B11"] == "Está em Iturama MG."
    assert res.linhas["SPV-15B15"] == "Está em Pimenta MG."
    assert "Uberlândia" in res.alertas["SPV-11B11"] and "hotel" in res.alertas["SPV-11B11"]


def test_sem_residencia_conhecida_continua_residencia():
    assert _res(casas={}).linhas["SPV-11B11"] == "Está na residência."


def test_hotel_lembrado_de_edicao_anterior():
    res = _res(hoteis={("SPV-15B15", "PIMENTA"): "Mirante do Lago Hotel"})
    assert res.linhas["SPV-15B15"] == "Está no Mirante do Lago Hotel em Pimenta MG."
    assert "lembrado" in res.alertas["SPV-15B15"]


def test_planilha_que_comeca_perto_da_saida_e_placa_sem_registro_avisam():
    res = _res()
    assert "06:59" in res.alertas["SPV-13B13"]          # saída real foi 06:57, antes do 1º registro
    assert res.linhas["SPV-18B18"] == "Está na residência."
    assert "Sem registros" in res.alertas["SPV-18B18"]


def test_aprende_residencia_so_com_o_carro_parado():
    casas = residencias_da_planilha(ler_exportacao_ss(str(DIA)))
    assert casas["SPV-06B06"]["cidade"] == "Ubá" and casas["SPV-06B06"]["lat"] is not None
    # 30/11: o SUP-05A05 passou a 103 km/h por um POI "Residência" de outra pessoa
    antigas = residencias_da_planilha(ler_exportacao_ss(str(FIX / "supervisores_2026-11-30.csv")))
    assert "SUP-05A05" not in antigas


def test_extrair_hotel_da_linha_editada():
    assert extrair_hotel("Está no Mirante do Lago Hotel em Pimenta MG.") == ("Mirante do Lago Hotel", "Pimenta")
    assert extrair_hotel("Saída do Hotel Real Palace em Santa Rita do Sapucaí MG as 06:53.") == ("Hotel Real Palace", "Santa Rita do Sapucaí")
    assert extrair_hotel("Está em Lavras MG.") is None
    assert extrair_hotel("Está na residência.") is None


def test_banco_guarda_residencias_sem_perder_coordenadas():
    banco.salvar_residencias({"TST-0A01": {"lat": -20.1, "lon": -44.2, "cidade": "Cláudio", "uf": "MG"}})
    banco.salvar_residencias({"TST-0A01": {"lat": None, "lon": None, "cidade": "Cláudio", "uf": "MG"}})
    assert banco.residencias_conhecidas()["TST-0A01"]["lat"] == -20.1


def test_editar_linha_com_hotel_fica_lembrado():
    c = cliente_logado()
    post(c, "/mensagem/editar", pagina="/", placa="TST-0A02", tipo="supervisores",
         texto="Está no Avenida Park Hotel em Iturama MG.")
    assert banco.hoteis_conhecidos()[("TST-0A02", "ITURAMA")] == "Avenida Park Hotel"


def test_importar_vinculos_colando_a_mensagem():
    msg = ("*Horário de saída dos Supervisores 01/12/2026*\n\nIMP-1A01 Fulano Teste: Saída da residência as 05:37.\n\n"
           "IMP-1A02 Ciclano Teste: Está em Lavras MG.\n\nlinha qualquer sem placa")
    c = cliente_logado()
    post(c, "/supervisores", pagina="/supervisores", acao="importar_mensagem", mensagem=msg)
    nomes = banco.nomes_por_placa()
    assert nomes["IMP-1A01"] == "Fulano Teste" and nomes["IMP-1A02"] == "Ciclano Teste"
    post(c, "/supervisores", pagina="/supervisores", acao="importar_mensagem", mensagem=msg)   # de novo: não duplica
    assert sum(1 for s in banco.listar_supervisores() if s["nome"] == "Fulano Teste") == 1
