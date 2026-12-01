"""Lógica fuzzy (Mamdani), nível de atenção e confiança das linhas."""
from pathlib import Path

import pytest

from fuzzy import E, NAO, OU, Regra, Sistema, Variavel, termos_padrao_saida, trap, tri
from mensagem_saidas import unidades
from mensagem_saidas.atencao import atencao_do_painel, avaliar
from mensagem_saidas.leitura import ler_exportacao_ss
from mensagem_saidas.painel import painel_frota, painel_placa
from mensagem_saidas.regras import montar_mensagem
from mensagem_saidas.supervisores import montar_mensagem_supervisores

FIX = Path(__file__).parent / "fixtures" / "ss"


# ------------------------------------------------------------ motor fuzzy
def test_pertinencias():
    t = trap(0, 2, 4, 6)
    assert [t(x) for x in (-1, 0, 1, 2, 3, 4, 5, 6, 7)] == [0, 0, .5, 1, 1, 1, .5, 0, 0]
    assert tri(0, 5, 10)(5) == 1 and tri(0, 5, 10)(2.5) == .5
    assert trap(0, 0, 1, 2)(0) == 1          # ombro esquerdo


def _sistema():
    return Sistema(
        entradas=[Variavel("d", 0, 10, {"perto": trap(0, 0, 2, 5), "longe": trap(3, 8, 10, 10)})],
        saidas=[Variavel("s", 0, 1, termos_padrao_saida())],
        regras=[Regra(("d", "perto"), "s", "alta", "perto"), Regra(("d", "longe"), "s", "baixa", "longe")],
    )


def test_deterministico_e_monotono():
    s = _sistema()
    valores = [s.avaliar({"d": d}).valores["s"] for d in (0, 2, 4, 6, 10)]
    assert valores == [s.avaliar({"d": d}).valores["s"] for d in (0, 2, 4, 6, 10)]   # mesma entrada, mesma saída
    assert valores == sorted(valores, reverse=True)                                   # mais perto, maior saída
    assert valores[0] > .75 and valores[-1] < .25


def test_sem_regra_ativa_fica_no_meio_e_operadores():
    s = Sistema([Variavel("x", 0, 10, {"a": trap(0, 0, 1, 2), "b": trap(8, 9, 10, 10)})],
                [Variavel("s", 0, 1, termos_padrao_saida())],
                [Regra(E(("x", "a"), ("x", "b")), "s", "alta"), Regra(NAO(OU(("x", "a"), ("x", "b"))), "s", "baixa")])
    assert s.avaliar({"x": 9}).valores["s"] == pytest.approx(.5)       # nenhuma regra ativa
    assert s.avaliar({"x": 5}).valores["s"] < .3                        # NÃO(a OU b) = 1


def test_motivos_e_validacoes():
    r = _sistema().avaliar({"d": 1})
    assert r.motivos("s", ("alta",)) == ["perto"] and r.motivos("s", ("baixa",)) == []
    with pytest.raises(ValueError):
        _sistema().avaliar({})
    with pytest.raises(ValueError):
        Sistema([], [Variavel("s", 0, 1, termos_padrao_saida())], [Regra(("x", "a"), "s", "enorme")])


# ------------------------------------------------------------ nível de atenção
def test_atencao_por_regras():
    assert avaliar(90, 0, 0, 0).nivel == "baixa"
    alta = avaliar(124, 30, 0, 0)
    assert alta.nivel == "alta" and any("124 km/h" in m for m in alta.motivos)
    assert avaliar(100, 10, 0, 0).nivel == "média"


def test_atencao_na_frota_destaca_quem_mais_correu():
    df = ler_exportacao_ss(str(FIX / "historico_completo_2026-11-27.csv"))
    frota = {l["placa"]: l["atencao"] for l in painel_frota(df)}
    assert frota["PLA-0A02"].nivel == "alta"                      # 124 km/h e muitos excessos
    assert max(frota, key=lambda p: frota[p].valor) == "PLA-0A02"
    assert sum(a.nivel == "alta" for a in frota.values()) == 1
    placa = painel_placa(df, "PLA-0A02")
    assert placa["atencao"].nivel == "alta" and atencao_do_painel(placa).motivos


# ------------------------------------------------------------ confiança das linhas
def test_dia_conferido_sai_todo_confiavel():
    r = montar_mensagem(ler_exportacao_ss(str(FIX / "historico_completo_2026-11-27.csv")), unidades.locais_atuais()[0])
    assert all(not c.confira for c in r.confianca.values()), {p: c for p, c in r.confianca.items() if c.confira}


def test_linhas_com_poucos_dados_pedem_conferencia():
    df = ler_exportacao_ss(str(FIX / "supervisores_2026-12-01.csv"))
    vinc = {f"SPV-{i:02d}B{i:02d}": f"S{i}" for i in (3, 11, 13, 17)}
    res = montar_mensagem_supervisores(df, vinc, unidades.locais_atuais()[0])
    assert not res.confianca["SPV-03B03"].confira and not res.confianca["SPV-17B17"].confira
    assert res.confianca["SPV-13B13"].confira and "começa só" in res.confianca["SPV-13B13"].motivos[0]
    assert res.confianca["SPV-11B11"].confira and any("1 registro" in m for m in res.confianca["SPV-11B11"].motivos)
    assert "Confira" in res.alertas["SPV-11B11"]
