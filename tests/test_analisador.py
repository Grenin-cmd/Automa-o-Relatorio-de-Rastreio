import unittest
from datetime import datetime

import pandas as pd

from analisador_rastreio import RastreamentoAnalyzer
from leitor_universal import LeitorRastreamento
from schema_universal import obter_configuracao
from arquivos import _extrair_header_robusto
from utils import resolver_placa_coluna as _resolver_placa_coluna


class RastreamentoAnalyzerTests(unittest.TestCase):
    def test_leitor_ianda_aceita_data_e_hora_separadas(self):
        df = pd.DataFrame(
            {
                "Placa": ["ABC1234"],
                "Data": ["15/01/2024"],
                "Hora": ["08:30:00"],
                "Latitude": [-23.5505],
                "Longitude": [-46.6333],
                "Velocidade": [42.5],
            }
        )

        eventos = LeitorRastreamento(obter_configuracao("IANDA")).converter_para_eventos(df, "IANDA")

        self.assertEqual(len(eventos), 1)
        self.assertEqual(eventos[0].placa, "ABC1234")
        self.assertEqual(eventos[0].data_hora.strftime("%Y-%m-%d %H:%M:%S"), "2024-01-15 08:30:00")
        latitude = eventos[0].latitude
        longitude = eventos[0].longitude
        if latitude is None:
            self.fail("Latitude não foi convertida")
        if longitude is None:
            self.fail("Longitude não foi convertida")
        self.assertAlmostEqual(latitude, -23.5505)
        self.assertAlmostEqual(longitude, -46.6333)

    def test_detecta_chegada_e_saida_em_ponto_de_interesse(self):
        analyzer = RastreamentoAnalyzer(
            pois=[{"nome": "Cliente A", "tipo": "cliente", "latitude": -23.5505, "longitude": -46.6333, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10}],
            velocidade_limite_kmh=10,
            tempo_parado_seg=120,
        )

        timestamps = [
            datetime(2026, 7, 9, 10, 0, 0),
            datetime(2026, 7, 9, 10, 1, 0),
            datetime(2026, 7, 9, 10, 2, 0),
            datetime(2026, 7, 9, 10, 3, 0),
            datetime(2026, 7, 9, 10, 4, 0),
        ]
        df = pd.DataFrame(
            {
                "timestamp": timestamps,
                "latitude": [-23.5505, -23.5505, -23.5505, -23.5505, -23.5505],
                "longitude": [-46.6333, -46.6333, -46.6333, -46.6333, -46.6333],
                "velocidade_kmh": [40, 5, 4, 4, 60],
            }
        )

        events = analyzer.detect_events(df)

        self.assertGreaterEqual(len(events), 2)
        self.assertIn("entrada", [event["tipo"] for event in events])
        self.assertIn("saida", [event["tipo"] for event in events])

    def test_relatorio_gps_resume_entrada_e_saida_sem_duplicar_parada_aberta(self):
        analyzer = RastreamentoAnalyzer(
            pois=[{"nome": "Cliente A", "tipo": "cliente", "latitude": -23.5505, "longitude": -46.6333, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10}],
            velocidade_limite_kmh=10,
            tempo_parado_seg=120,
        )
        df = pd.DataFrame(
            {
                "timestamp": [
                    datetime(2026, 10, 1, 10, 0),
                    datetime(2026, 10, 1, 10, 10),
                    datetime(2026, 10, 1, 10, 11),
                ],
                "latitude": [-23.5505, -23.5505, -23.5600],
                "longitude": [-46.6333, -46.6333, -46.6400],
                "velocidade_kmh": [0, 0, 40],
            }
        )

        report = analyzer.gerar_relatorio(df)

        self.assertIn("Chegou em Cliente A às 10:00 e saiu às 10:11.", report)
        self.assertNotIn("ENTRADA |", report)
        self.assertNotIn("SAIDA |", report)

    def test_relatorio_gps_omite_parada_fechada_com_menos_de_dez_minutos(self):
        analyzer = RastreamentoAnalyzer(
            pois=[{"nome": "Cliente A", "tipo": "cliente", "latitude": -23.5505, "longitude": -46.6333, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10}],
        )
        df = pd.DataFrame(
            {
                "timestamp": [
                    datetime(2026, 10, 1, 10, 0),
                    datetime(2026, 10, 1, 10, 5),
                    datetime(2026, 10, 1, 10, 6),
                ],
                "latitude": [-23.5505, -23.5505, -23.5600],
                "longitude": [-46.6333, -46.6333, -46.6400],
                "velocidade_kmh": [0, 0, 40],
            }
        )

        report = analyzer.gerar_relatorio(df)

        self.assertEqual(report, "Nenhum evento relevante detectado.")

    def test_relatorio_gps_mostra_parada_em_andamento_uma_vez(self):
        analyzer = RastreamentoAnalyzer(
            pois=[{"nome": "Cliente A", "tipo": "cliente", "latitude": -23.5505, "longitude": -46.6333, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10}],
            velocidade_limite_kmh=10,
            tempo_parado_seg=120,
        )
        df = pd.DataFrame(
            {
                "timestamp": [
                    datetime(2026, 10, 1, 10, 0),
                    datetime(2026, 10, 1, 10, 2),
                    datetime(2026, 10, 1, 10, 10),
                ],
                "latitude": [-23.5505, -23.5505, -23.5505],
                "longitude": [-46.6333, -46.6333, -46.6333],
                "velocidade_kmh": [0, 0, 0],
            }
        )

        report = analyzer.gerar_relatorio(df)

        self.assertEqual(report.count("Está em Cliente A desde 10:00."), 1)

    def test_relatorio_gps_escolhe_poi_mais_proximo_quando_raios_se_sobrepoem(self):
        analyzer = RastreamentoAnalyzer(
            pois=[
                {"nome": "Cliente A", "tipo": "cliente", "latitude": -23.5505, "longitude": -46.6333, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10},
                {"nome": "Loja B", "tipo": "cliente", "latitude": -23.5505, "longitude": -46.6323, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10},
            ],
            velocidade_limite_kmh=10,
            tempo_parado_seg=120,
        )
        df = pd.DataFrame(
            {
                "timestamp": [
                    datetime(2026, 10, 1, 10, 0),
                    datetime(2026, 10, 1, 10, 10),
                    datetime(2026, 10, 1, 10, 11),
                ],
                "latitude": [-23.5505, -23.5505, -23.5600],
                "longitude": [-46.6333, -46.6333, -46.6400],
                "velocidade_kmh": [0, 0, 40],
            }
        )

        report = analyzer.gerar_relatorio(df)

        self.assertEqual(report.count("Cliente A"), 1)
        self.assertNotIn("Loja B", report)

    def test_gerar_relatorio_plataforma_csv(self):
        analyzer = RastreamentoAnalyzer(pois=[], velocidade_limite_kmh=10, tempo_parado_seg=120)
        df = pd.DataFrame(
            {
                "Data": ["2026-07-09 10:00:00", "2026-07-09 10:05:00", "2026-07-09 10:10:00", "2026-07-09 10:15:00", "2026-07-09 10:25:00"],
                "POI": ["CD", "CD", "CD", "CD", "Matriz"],
                "POI - Distância": [150, 150, 150, 150, 250],
                "Velocidade": [0, 0, 0, 0, 60],
            }
        )
        report = analyzer.gerar_relatorio(df)
        self.assertIn("Relatório de rastreamento", report)
        self.assertIn("Chegou no CD às", report)
        self.assertIn("saiu às", report)

    def test_nao_registra_parada_curta(self):
        analyzer = RastreamentoAnalyzer(pois=[], velocidade_limite_kmh=10, tempo_parado_seg=120)
        df = pd.DataFrame(
            {
                "Data": ["2026-07-09 10:00:00", "2026-07-09 10:05:00", "2026-07-09 10:08:00", "2026-07-09 10:10:00"],
                "POI": ["CD", "CD", "CD", "Matriz"],
                "POI - Distância": [150, 150, 150, 250],
                "Velocidade": [0, 0, 0, 60],
            }
        )
        report = analyzer.gerar_relatorio(df)
        self.assertEqual(report, "Nenhum evento relevante detectado.")

    def test_está_na_matriz_quando_nao_houve_saida(self):
        analyzer = RastreamentoAnalyzer(pois=[], velocidade_limite_kmh=10, tempo_parado_seg=120)
        df = pd.DataFrame(
            {
                "Data": ["2026-07-09 10:00:00", "2026-07-09 10:02:00", "2026-07-09 10:04:00"],
                "POI": ["Matriz", "Matriz", "Matriz"],
                "POI - Distância": [150, 150, 150],
                "Velocidade": [0, 0, 0],
            }
        )
        report = analyzer.gerar_relatorio(df)
        self.assertIn("Está na matriz", report)

    def test_trata_camara_fria_como_matriz(self):
        analyzer = RastreamentoAnalyzer(pois=[], velocidade_limite_kmh=10, tempo_parado_seg=120)
        df = pd.DataFrame(
            {
                "Data": ["2026-07-09 10:00:00", "2026-07-09 10:10:00"],
                "POI": ["Camara Fria", "Camara Fria"],
                "POI - Distância": [150, 150],
                "Velocidade": [0, 0],
            }
        )
        report = analyzer.gerar_relatorio(df)
        self.assertIn("Está na matriz", report)

    def test_nao_detecta_evento_quando_o_veiculo_passa_rapido(self):
        analyzer = RastreamentoAnalyzer(
            pois=[{"nome": "Posto X", "tipo": "posto", "latitude": -23.5505, "longitude": -46.6333, "raio_metros": 300, "tempo_parado_seg": 120, "velocidade_maxima_kmh": 10}],
            velocidade_limite_kmh=10,
            tempo_parado_seg=120,
        )

        df = pd.DataFrame(
            {
                "timestamp": [datetime(2026, 7, 9, 10, 0, 0), datetime(2026, 7, 9, 10, 0, 30)],
                "latitude": [-23.5505, -23.5505],
                "longitude": [-46.6333, -46.6333],
                "velocidade_kmh": [50, 55],
            }
        )

        events = analyzer.detect_events(df)
        self.assertEqual(events, [])

    def test_leitor_usa_identificador_como_placa_quando_prefixo_esta_vazio(self):
        leitor = LeitorRastreamento()
        df = pd.DataFrame(
            {
                "Prefixo": ["", ""],
                "Identificador": ["RVF6747", "RVF6747"],
                "Endereço": ["Avenida Dario Grossi, Manhuaçu", "Avenida Dario Grossi, Manhuaçu"],
                "Latitude": [-20.2562, -20.2562],
                "Longitude": [-42.0282, -42.0282],
                "Data/Hora": ["2026-10-01 09:31:20", "2026-10-01 09:32:20"],
                "Velocidade": [0, 0],
            }
        )

        eventos = leitor.converter_para_eventos(df, "GENERICA")
        self.assertEqual(len(eventos), 2)
        self.assertTrue(all(evento.placa == "RVF6747" for evento in eventos))

    def test_extrai_header_ignora_titulo_da_planilha(self):
        df = pd.DataFrame(
            [
                ["wisevia"],
                ["RELATÓRIO DE ANÁLISE GPS"],
                ["Prefixo", "Identificador", "Endereço", "Latitude", "Longitude", "Data/Hora", "Velocidade"],
                ["", "RVF6747", "Avenida Dario Grossi", "-20.2562", "-42.0282", "2026-10-01 09:31:20", 0],
            ]
        )

        result = _extrair_header_robusto(df)
        self.assertEqual(list(result.columns), ["Prefixo", "Identificador", "Endereço", "Latitude", "Longitude", "Data/Hora", "Velocidade"])
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["Identificador"], "RVF6747")
        _, placa_col = _resolver_placa_coluna(result)
        self.assertEqual(placa_col, "Identificador")


if __name__ == "__main__":
    unittest.main()
