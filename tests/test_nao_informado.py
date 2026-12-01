"""'Não informado' na coluna POI da SS não é nome de lugar em nenhuma aba."""
from pathlib import Path

import pandas as pd

from analise import find_missing_poi_rows, gerar_resumo_geral_placas, gerar_timeline_viagem
from arquivos import carregar_arquivo, limpar_sem_poi

D2 = Path(__file__).parent / "fixtures" / "ss" / "historico_completo_2026-11-27.csv"


def test_limpa_textos_de_sem_poi():
    df = limpar_sem_poi(pd.DataFrame({"poi": ["Não informado", "CECOTI MATRIZ", "-", "", None], "poi_distancia": [1, 2, 3, 4, 5]}))
    assert [v if isinstance(v, str) else None for v in df["poi"]] == [None, "CECOTI MATRIZ", None, None, None]
    assert df["poi_distancia"].tolist() == [1, 2, 3, 4, 5]


def test_nenhuma_aba_mostra_nao_informado_e_a_parada_longa_aparece():
    df = carregar_arquivo(str(D2))
    assert not df["poi"].astype(str).str.contains("informad", case=False).any()
    resumo = gerar_resumo_geral_placas(df, [], 200)
    assert "Não informado" not in resumo
    assert "PLA-0A06: Chegou no local sem POI em Atibaia SP às 22:48" in resumo
    assert "EM ARAÚJOS em Araújos" not in resumo                       # não repete a cidade do nome
    eventos = gerar_timeline_viagem(df, "PLA-0A06", [], 110.0, 200)
    assert any(e["tipo"] == "parada_suspeita" for e in eventos)


def test_parada_desligada_com_registros_espacados_conta():
    df = carregar_arquivo(str(D2))
    linhas, _ = find_missing_poi_rows(df[df["placa"] == "PLA-0A06"], 200, set(), [])
    assert linhas and (linhas[0]["Fim"] - linhas[0]["Início"]).total_seconds() > 4 * 3600
