import unittest
from unittest.mock import patch

import pandas as pd

from analise_conducao import analisar_conducao, pergunta_relacionada, responder_com_dados
from agente_refinamento import AgenteRefinamento


class AnaliseConducaoTests(unittest.TestCase):
    def test_agrega_dados_telematicos_e_gera_recomendacoes_com_base_em_eventos(self):
        df = pd.DataFrame(
            {
                "Placa": ["ABC1234"] * 4,
                "Data/Hora": [
                    "2026-10-01 08:00:00",
                    "2026-10-01 08:01:00",
                    "2026-10-01 08:02:00",
                    "2026-10-01 08:03:00",
                ],
                "Velocidade": [30, 40, 35, 45],
                "Faixa": [1, 1, 2, 2],
                "Tipo de Direção": ["Urbana", "Urbana", "Rodoviária", "Rodoviária"],
                "Frenagem Brusca": [False, True, False, False],
            }
        )

        resultado = analisar_conducao(df)

        self.assertEqual(resultado["registros"], 4)
        self.assertEqual(resultado["velocidade_media"], 37.5)
        self.assertEqual(resultado["velocidade_maxima"], 45.0)
        self.assertEqual(resultado["mudancas_faixa"], 1)
        self.assertEqual(resultado["eventos"], [{"label": "Frenagem brusca", "value": 1}])
        self.assertTrue(any("frenagens" in item.lower() for item in resultado["recomendacoes"]))
        self.assertEqual(resultado["faixas"][0], {"label": "1", "value": 2})
        self.assertEqual(resultado["velocidade_series"][0]["label"], "08:00")
        self.assertEqual(
            [item["faixa"] for item in resultado["distribuicao_velocidade"]],
            ["0 km/h", "1–60 km/h", "61–80 km/h", "81–100 km/h", "101–120 km/h", "Acima de 120 km/h"],
        )
        self.assertAlmostEqual(sum(item["percentual"] for item in resultado["distribuicao_velocidade"]), 100)

    def test_agrupa_registros_de_excesso_em_episodios_com_local_e_duracao(self):
        resultado = analisar_conducao(
            pd.DataFrame(
                {
                    "Data": [
                        "01/10/2026 08:00:00",
                        "01/10/2026 08:02:00",
                        "01/10/2026 08:04:00",
                        "01/10/2026 08:20:00",
                    ],
                    "Velocidade": [80, 95, 105, 90],
                    "Evento": ["", "EXCESSO VELOCIDADE", "EXCESSO VELOCIDADE", "EXCESSO VELOCIDADE"],
                    "Local": ["Av. A", "Av. A", "Av. B", "Rua C"],
                }
            )
        )

        excessos = resultado["excessos"]
        self.assertEqual(excessos["quantidade"], 3)
        self.assertEqual(len(excessos["episodios"]), 2)
        self.assertEqual(excessos["episodios"][0]["eventos"], 2)
        self.assertEqual(excessos["episodios"][0]["pico"], 105)
        self.assertEqual(excessos["episodios"][0]["locais"], ["Av. A", "Av. B"])
        self.assertEqual(excessos["episodios"][0]["duracao"], "2min")
        self.assertEqual(excessos["episodios"][1]["eventos"], 1)

    def test_preserva_timestamps_de_registros_com_indice_original(self):
        df = pd.DataFrame(
            {
                "Data/Hora": ["2026-10-01 08:00:00", "2026-10-01 08:01:00", "2026-10-01 08:02:00"],
                "Velocidade": [20, 30, 40],
            }
        ).iloc[1:]

        resultado = analisar_conducao(df)

        self.assertEqual([item["label"] for item in resultado["velocidade_series"]], ["08:01", "08:02"])

    def test_velocidade_inclui_coordenadas_e_preserva_pico_ao_reduzir_pontos(self):
        df = pd.DataFrame(
            {
                "Data/Hora": pd.date_range("2026-10-01 08:00:00", periods=100, freq="min"),
                "Velocidade": [80 if indice == 53 else min(indice, 60) for indice in range(100)],
                "Latitude": [-23.5505] * 100,
                "Longitude": [-46.6333] * 100,
            }
        )

        resultado = analisar_conducao(df)

        self.assertEqual(len(resultado["velocidade_series"]), 100)
        self.assertEqual(resultado["pico_velocidade"]["value"], 80.0)
        self.assertEqual(resultado["pico_velocidade"]["timestamp"], "01/10/2026 08:53:00")
        self.assertEqual(resultado["pico_velocidade"]["latitude"], -23.5505)
        self.assertEqual(resultado["pico_velocidade"]["longitude"], -46.6333)

    def test_downsample_mantem_limite_de_pontos_e_pico(self):
        registros = 1500
        df = pd.DataFrame(
            {
                "Data": pd.date_range("2026-10-01", periods=registros, freq="2min").strftime("%d/%m/%y %H:%M:%S"),
                "Velocidade": [95 if indice == 743 else indice % 70 for indice in range(registros)],
            }
        )

        resultado = analisar_conducao(df)

        self.assertLessEqual(len(resultado["velocidade_series"]), 1000)
        self.assertEqual(resultado["pico_velocidade"]["value"], 95.0)
        self.assertEqual(resultado["pico_velocidade"]["timestamp"], "02/10/2026 00:46:00")

    def test_nao_associa_link_de_mapa_sem_coordenadas_validas(self):
        resultado = analisar_conducao(pd.DataFrame({"Velocidade": [30], "Latitude": [120], "Longitude": [10]}))

        self.assertNotIn("latitude", resultado["pico_velocidade"])
        self.assertNotIn("longitude", resultado["pico_velocidade"])

    def test_comparativo_expoe_tempo_parado_com_ignicao_para_ordenacao(self):
        df = pd.DataFrame(
            {
                "Placa": ["AAA1", "AAA1", "BBB2", "BBB2"],
                "Data/Hora": [
                    "2026-10-01 08:00:00",
                    "2026-10-01 08:04:00",
                    "2026-10-01 08:00:00",
                    "2026-10-01 08:04:00",
                ],
                "Velocidade": [0, 0, 0, 0],
                "Ignição": ["ligada", "ligada", "desligada", "desligada"],
            }
        )
        resultado = analisar_conducao(df)

        por_placa = {item["placa"]: item for item in resultado["comparativo_placas"]}
        self.assertEqual(por_placa["AAA1"]["parado_ignicao_segundos"], 240)
        self.assertEqual(por_placa["BBB2"]["parado_ignicao_segundos"], 0)
        for placa, comparativo in por_placa.items():
            completo = analisar_conducao(df[df["Placa"] == placa].drop(columns="Placa"))
            self.assertEqual(comparativo["velocidade_maxima"], completo["velocidade_maxima"])
            self.assertEqual(comparativo["excessos"], (completo["excessos"] or {}).get("quantidade"))
            self.assertEqual(
                comparativo["parado_ignicao_segundos"],
                (completo["tempos"] or {}).get("parado_ignicao_segundos"),
            )

    def test_erro_explicito_quando_nao_ha_colunas_de_conducao(self):
        with self.assertRaisesRegex(ValueError, "Não foram encontradas colunas telemáticas"):
            analisar_conducao(pd.DataFrame({"Placa": ["ABC1234"], "POI": ["Cliente"]}))

    def test_respostas_locais_respondem_apenas_com_dados_agregados(self):
        metricas = analisar_conducao(
            pd.DataFrame({"Faixa": [1, 1, 2], "Velocidade": [20, 40, 30]})
        )

        self.assertIn("faixa mais registrada foi 1", responder_com_dados("Qual faixa foi mais usada?", metricas))
        self.assertIn("média registrada foi 30.0 km/h", responder_com_dados("Qual a velocidade média?", metricas))
        self.assertFalse(pergunta_relacionada("Me conte uma receita de bolo"))
        self.assertTrue(pergunta_relacionada("Quais faixas foram usadas?"))

    def test_chat_ignora_assuntos_fora_de_conducao_sem_chamar_ia(self):
        agente = AgenteRefinamento()
        with patch.object(agente, "_chamar_ia_com_fallback") as chamar_ia:
            resposta = agente.responder_chat_conducao("Qual a previsão do tempo?", {})

        chamar_ia.assert_not_called()
        self.assertIn("apenas sobre os dados de condução", resposta)

    def test_recomendacoes_ia_faz_fallback_deterministico(self):
        agente = AgenteRefinamento()
        metricas = {
            "recomendacoes": ["Planejar mudanças de faixa."],
            "registros": 4,
        }
        with patch.object(agente, "_chamar_ia_com_fallback", return_value=None):
            resposta = agente.gerar_recomendacoes_conducao(metricas)

        self.assertEqual(resposta, ["Planejar mudanças de faixa."])


if __name__ == "__main__":
    unittest.main()
