import io
import json
import re
from pathlib import Path

import banco
from mensagem_saidas import unidades
from mensagem_saidas.leitura import ler_exportacao_ss
from mensagem_saidas.supervisores import montar_mensagem_supervisores, montar_texto_supervisores
from tests.helpers_web import cliente_logado, token

FIX = Path(__file__).parent / "fixtures" / "ss"
VINCULOS = json.loads((FIX / "vinculos_supervisores_2026-11-30.json").read_text(encoding="utf-8"))
SEM_SAIDA = "SUP-18A18"   # UEC-7J37: um único registro, já andando


def _res():
    return montar_mensagem_supervisores(ler_exportacao_ss(str(FIX / "supervisores_2026-11-30.csv")), VINCULOS, unidades.LOCAIS)


def _mins(s):
    return [int(h) * 60 + int(m) for h, m in re.findall(r"(\d{2}):(\d{2})", s)]


def test_bate_com_gabarito_dos_supervisores():
    res = _res()
    blocos = (FIX / "gabarito_supervisores_2026-11-30.txt").read_text(encoding="utf-8").strip().split("\n\n")
    texto = montar_texto_supervisores(res.data_mensagem, res.linhas, res.nomes)
    assert texto.split("\n\n")[0] == blocos[0]
    geradas = {b.split(" ", 1)[0]: b for b in texto.split("\n\n")[1:]}
    for esperada in blocos[1:]:
        placa = esperada.split(" ", 1)[0]
        gerada = geradas[placa]
        assert re.sub(r"\d{2}:\d{2}", "HH:MM", gerada) == re.sub(r"\d{2}:\d{2}", "HH:MM", esperada), (gerada, esperada)
        assert all(abs(a - b) <= 2 for a, b in zip(_mins(gerada), _mins(esperada))), (gerada, esperada)


def test_so_placas_vinculadas_em_ordem_alfabetica_incluindo_sem_registro():
    res = _res()
    assert list(res.linhas) == sorted(VINCULOS)          # a planilha vem em ordem alfabética
    assert "SUP-01A01" not in res.linhas                 # placa da planilha sem supervisor


def test_placa_sem_registro_da_saida_fica_em_transito_com_alerta():
    res = _res()
    assert res.linhas[SEM_SAIDA] == "Em trânsito."
    assert "confira" in res.alertas[SEM_SAIDA].lower()


def test_edicao_entra_no_texto():
    res = _res()
    texto = montar_texto_supervisores(res.data_mensagem, res.linhas, res.nomes, {SEM_SAIDA: "Saída da residência as 06:30."})
    assert f"{SEM_SAIDA} {VINCULOS[SEM_SAIDA]}: Saída da residência as 06:30." in texto


def test_aba_dos_supervisores_mostra_mensagem_e_permite_editar():
    for placa, nome in VINCULOS.items():
        sid = next((s["id"] for s in banco.listar_supervisores() if s["nome"] == nome), None) or banco.salvar_supervisor(nome)
        banco.vincular_placa(placa, sid)
    try:
        c = cliente_logado()
        dados = (FIX / "supervisores_2026-11-30.csv").read_bytes()
        c.post("/", data={"csrf_token": token(c, "/"), "arquivo": (io.BytesIO(dados), "sup.csv")}, content_type="multipart/form-data")
        html = c.get("/?aba=supervisores").get_data(as_text=True)
        assert "Horário de saída dos Supervisores 30/11/2026" in html and "sem registro da saída" in html.lower()
        c.post("/mensagem/editar", data={"csrf_token": token(c, "/"), "placa": SEM_SAIDA, "texto": "Saída da residência as 06:30.",
                                         "acao": "salvar", "tipo": "supervisores"})
        html = c.get("/?aba=supervisores").get_data(as_text=True)
        assert f"{SEM_SAIDA} {VINCULOS[SEM_SAIDA]}: Saída da residência as 06:30." in html
        assert "Horário de saída dos Supervisores" in c.get("/historico?tipo=supervisores").get_data(as_text=True) or \
            "30/11/2026" in c.get("/historico?tipo=supervisores").get_data(as_text=True)
    finally:
        for placa in VINCULOS:
            banco.desvincular_placa(placa)
