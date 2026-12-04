"""Aprender com as correções, hábitos por placa / motivo da parada, "por que esta linha" e erros.log."""
import uuid
from datetime import date, datetime
from pathlib import Path

import banco
import registro
from mensagem_saidas import unidades
from mensagem_saidas.aprendizado import analisar, trocas
from mensagem_saidas.habitos import classe_habito, motivo_provavel, paradas_com_motivo, peso, visitas_da_planilha
from mensagem_saidas.leitura import ler_exportacao_ss
from mensagem_saidas.regras import montar_mensagem
from tests.helpers_web import cliente_logado, post

FIX = Path(__file__).parent / "fixtures" / "ss"
D2 = FIX / "historico_completo_2026-11-27.csv"


# ------------------------------------------------------------ 3. aprender com as correções
def test_trocas_juntam_trechos_e_ignoram_horario():
    assert trocas("Saída do Cecoti CD Ptm as 06:30.", "Saída do CD de Patos as 06:30.")[0] == [("Cecoti CD Ptm", "CD de Patos")]
    assert trocas("Saída da Matriz as 05:41.", "Saída da Matriz as 05:43.") == ([], "horário")


def _hist(dia, gerada, enviada, placa="AAA-1A11"):
    return ("carretas", {"data": dia, "linhas": {placa: gerada, "BBB-2B22": "Está na Matriz."}, "edicoes": {placa: enviada}})


def test_sugere_so_o_que_se_repete_em_dias_diferentes():
    um_dia = [_hist(date(2026, 11, 26), "Chegada no Cecoti CD Ptm as 06:30.", "Chegada no CD de Patos as 06:30.")]
    assert analisar(um_dia).sugestoes == []
    dois = um_dia + [_hist(date(2026, 11, 27), "Saída do Cecoti CD Ptm as 07:05.", "Saída do CD de Patos as 07:05.", "CCC-3C33")]
    r = analisar(dois)
    assert [s.regra for s in r.sugestoes] == ["Substitua 'Cecoti CD Ptm' por 'CD de Patos'"]
    assert r.linhas_editadas == 2 and r.linhas_total == 4
    assert analisar(dois, {r.sugestoes[0].chave}).sugestoes == []          # ignorada não volta


def test_criar_regra_pela_sugestao_vale_na_mensagem():
    c = cliente_logado()
    sufixo = uuid.uuid4().hex[:4].upper()
    for dia in (date(2025, 1, 6), date(2025, 1, 7)):
        banco.salvar_historico(dia, "x.csv", {"PLA-0A01": f"Saída da Matriz as 05:41. Chegada no Local{sufixo} as 06:00."},
                               {"PLA-0A01": f"Saída da Matriz as 05:41. Chegada no Ponto Novo{sufixo} as 06:00."}, "teste")
    html = c.get("/historico").get_data(as_text=True)
    assert f"Local{sufixo}" in html and "Fixar como regra" in html
    from mensagem_saidas.aprendizado import _norm
    chave = f"{_norm('Local' + sufixo)}→{_norm('Ponto Novo' + sufixo)}"
    post(c, "/historico/aprendizado", pagina="/historico", chave=chave, acao="aceitar")
    regras = banco.regras_da_mensagem()
    assert any(f"Ponto Novo{sufixo}" in r["descricao"] for r in regras)
    assert not any(f"Ponto Novo{sufixo}" in r["descricao"] for r in banco.regras_do_relatorio())


# ------------------------------------------------------------ 4. hábitos e motivo provável
def test_motivo_provavel_por_bayes():
    assert motivo_provavel("POSTO JALÉ BR-262", None, 12, datetime(2026, 11, 27, 0, 30), "primeira").nome == "abastecimento"
    assert motivo_provavel("RESTAURANTE PONTO DO PEIXE", None, 35, datetime(2026, 11, 27, 12, 10), "primeira").nome == "refeição"
    assert motivo_provavel("Residência Pessoa 01", None, 600, datetime(2026, 11, 26, 19), "habitual").nome == "residência"
    assert motivo_provavel("HOTEL REAL PALACE", None, 600, datetime(2026, 11, 26, 20), "conhecido").nome == "pernoite/descanso"
    m = motivo_provavel("", "CD", 80, datetime(2026, 11, 27, 0, 5), "primeira")
    assert m.nome == "carga/descarga" and abs(sum(m.hipoteses.values()) - 1) < 1e-9


def test_habitos_contam_um_por_dia_e_esquecem():
    df = ler_exportacao_ss(str(D2))
    locais = unidades.locais_atuais()[0]
    visitas = [v for v in visitas_da_planilha(df, locais) if v["placa"] == "PLA-0A03"]
    assert visitas
    placa = f"HAB-{uuid.uuid4().hex[:4].upper()}"
    visitas = [{**v, "placa": placa} for v in visitas]
    banco.registrar_habitos(visitas, date(2026, 11, 25))
    banco.registrar_habitos(visitas, date(2026, 11, 25))       # mesma planilha de novo: não conta
    banco.registrar_habitos(visitas, date(2026, 11, 26))
    banco.registrar_habitos(visitas, date(2026, 11, 27))
    h = banco.habitos_da_placa(placa)
    assert {v["visitas"] for v in h.values()} == {3}
    regs = df[df.placa == "PLA-0A03"].sort_values("data_hora")
    paradas = paradas_com_motivo(regs, locais, h, date(2026, 11, 27))
    assert any(p["classe_habito"] == "conhecido" for p in paradas)    # 3 visitas, a de hoje não conta → 2
    assert classe_habito(peso(5, "2026-11-27", date(2026, 11, 27))) == "habitual"
    assert classe_habito(peso(5, "2025-11-27", date(2026, 11, 27))) == "primeira"   # um ano sem voltar: esquecido


# ------------------------------------------------------------ 5. por que esta linha / erros.log
def test_por_que_esta_linha():
    r = montar_mensagem(ler_exportacao_ss(str(D2)), unidades.locais_atuais()[0])
    porque = r.explicacoes["PLA-0A02"]
    assert porque[0].startswith("Passou a noite em: Matriz")
    assert any(t.startswith("Saída às 22:5") for t in porque)
    assert any("Ficou de fora" in t and "mínimo 30 min" in t for t in porque)
    assert any(t.startswith("Entrou: CD de Uberlândia") for t in porque)


def test_erros_log_registra_e_baixa():
    try:
        raise RuntimeError("falha de teste 123")
    except RuntimeError as exc:
        registro.erro("Contexto de teste", exc)
    assert "falha de teste 123" in registro.ultimas_linhas()
    c = cliente_logado()
    assert "falha de teste 123" in c.get("/erros.log").get_data(as_text=True)



def test_correcao_repetida_em_dois_dias_e_aplicada_sozinha_so_na_placa():
    from mensagem_saidas.aprendizado import aplicar_aprendidas
    dois = [_hist(date(2026, 11, 26), "Chegada no Cecoti CD Ptm as 06:30.", "Chegada no CD de Patos as 06:30."),
            _hist(date(2026, 11, 27), "Saída do Cecoti CD Ptm as 07:05.", "Saída do CD de Patos as 07:05.")]
    aprendidas = analisar(dois).sugestoes
    assert aprendidas[0].so_da_placa == "AAA-1A11"
    linhas = {"AAA-1A11": "Saída do Cecoti CD Ptm as 05:00.", "ZZZ-9Z99": "Saída do Cecoti CD Ptm as 05:10."}
    feitas = aplicar_aprendidas(linhas, aprendidas)
    assert linhas == {"AAA-1A11": "Saída do CD de Patos as 05:00.", "ZZZ-9Z99": "Saída do Cecoti CD Ptm as 05:10."}
    assert "Correção aprendida" in feitas["AAA-1A11"][0]


def test_fluxo_real_aprende_e_aplica_na_mensagem():
    """Corrige a mesma linha em dois dias pela tela; no terceiro envio a correção já vem feita."""
    import io as _io
    from tests.helpers_web import token as _token
    c = cliente_logado()

    def enviar():
        c.post("/", data={"csrf_token": _token(c, "/"), "arquivo": (_io.BytesIO(D2.read_bytes()), D2.name)},
               content_type="multipart/form-data")

    enviar()
    post(c, "/mensagem/editar", pagina="/", placa="PLA-0A05", texto="Saída do CD BH Contagem as 05:51.")
    # simula o mesmo erro corrigido num dia anterior (o Histórico guarda por data)
    reg = banco.obter_historico("2026-11-27")
    banco.salvar_historico(date(2026, 11, 20), "antigo.csv", {"PLA-0A05": reg["linhas"]["PLA-0A05"]},
                           {"PLA-0A05": reg["edicoes"]["PLA-0A05"]}, "teste")
    enviar()                                                      # reenvio do dia: correção mantida
    assert banco.obter_historico("2026-11-27")["edicoes"].get("PLA-0A05")
    html = c.get("/?aba=mensagem").get_data(as_text=True)
    assert "CD BH Contagem" in html and "Correção aprendida aplicada" in html
    # a correção não se apaga sozinha: depois de aplicada (e gravada), continua valendo nos próximos envios
    enviar()
    enviar()
    assert "Correção aprendida aplicada" in c.get("/?aba=mensagem").get_data(as_text=True)
