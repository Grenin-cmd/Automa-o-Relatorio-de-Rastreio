import unittest
from io import BytesIO
from unittest.mock import patch

import pandas as pd
from werkzeug.datastructures import FileStorage


from analise_conducao import analisar_conducao, comparar_placas
from agente_refinamento import AgenteRefinamento
import arquivos
from arquivos import carregar_arquivo


class SStelematicaTests(unittest.TestCase):
    def test_historico_latin1_combina_data_hora_e_le_velocidade_textual(self):
        conteudo = (
            "Placa;Grupo;Data;Hora;Endereço;Velocidade;Ignição;Evento;POI;Distância\n"
            "ABC1234;Frota;01/10/26;08:00:00;São Paulo;0 km/h;Ligada;INICIO DE VIAGEM;Base;0\n"
            "ABC1234;Frota;01/10/26;08:02:00;São Paulo;24 km/h;Ligada;IGNIÇÃO LIGADA;Base;1\n"
        ).encode("latin-1")

        df = carregar_arquivo(FileStorage(stream=BytesIO(conteudo), filename="historico.csv"))
        metricas = analisar_conducao(df)

        self.assertIn("endereco", df.columns)
        self.assertEqual(metricas["velocidade_media_movimento"], 24)
        self.assertEqual(metricas["velocidade_media_geral"], 12)
        self.assertEqual(metricas["velocidade_series"][0]["horario"], "01/10/2026 08:00:00")
        self.assertEqual(metricas["tempos"]["parado"], "2min")
        self.assertEqual(metricas["visitas_poi"][0]["data"], "01/10/2026")
        self.assertEqual(metricas["visitas_poi"][0]["entrada"], "08:00")
        self.assertEqual(metricas["visitas_poi"][0]["saida"], "08:02")
        self.assertEqual(metricas["visitas_poi"][0]["permanencia"], "2min")

    def test_historico_completo_cp1252_calcula_viagem_excesso_pois_e_coordenadas(self):
        conteudo = (
            "Placa;Data;Categoria;Descrição;Local;Velocidade;Evento;POI;POI - Distância;"
            "Latitude / Longitude;Link Google\n"
            "ABC1234;01/10/26 08:00:00;Viagem;Início;Garagem;0;INICIO DE VIAGEM;Base;0;"
            "-23.5505 / -46.6333;https://maps.example/1\n"
            "ABC1234;01/10/26 08:02:00;Ignição;Ligada;Garagem;0;IGNIÇÃO LIGADA;Base;0;"
            "-23.5510 / -46.6338;https://maps.example/2\n"
            "ABC1234;01/10/26 08:04:00;Velocidade;Limite de velocidade 80 km/h;Avenida;100;"
            "EXCESSO VELOCIDADE NO SECO;Cliente;5;-23.5520 / -46.6340;https://maps.example/3\n"
            "ABC1234;01/10/26 08:06:00;Viagem;Fim;Cliente;0;FIM DE VIAGEM;Cliente;0;"
            "-23.5530 / -46.6350;https://maps.example/4\n"
        ).encode("cp1252")

        df = carregar_arquivo(FileStorage(stream=BytesIO(conteudo), filename="historico-completo.csv"))
        metricas = analisar_conducao(df)

        self.assertEqual(metricas["resumo_viagem"]["duracao"], "6min")
        self.assertEqual(metricas["resumo_viagem"]["local_partida"], "Base")
        self.assertEqual(metricas["resumo_viagem"]["local_chegada"], "Cliente")
        self.assertEqual(metricas["tempos"]["movimento"], "2min")
        self.assertEqual(metricas["tempos"]["parado"], "4min")
        self.assertEqual(metricas["tempos"]["parado_ignicao"], "2min")
        self.assertEqual(metricas["excessos"]["quantidade"], 1)
        self.assertEqual(metricas["excessos"]["velocidade_pico"], 100)
        self.assertEqual(metricas["excessos"]["duracao"], "2min")
        self.assertEqual(len(metricas["excessos"]["episodios"]), 1)
        self.assertEqual(metricas["excessos"]["episodios"][0]["local_principal"], "Cliente")
        self.assertEqual(metricas["limite_velocidade"], 80)
        self.assertEqual(len(metricas["visitas_poi"]), 2)
        self.assertEqual(len(metricas["trajeto_mapa"]), 4)
        self.assertEqual({evento["tipo"] for evento in metricas["eventos_principais"]}, {
            "inicio_viagem", "ignicao_ligada", "excesso", "fim_viagem"
        })

    def test_comparativo_so_aparece_com_multiplas_placas(self):
        df = pd.DataFrame(
            {
                "Placa": ["ABC1234", "ABC1234", "XYZ5678", "XYZ5678"],
                "Data": ["01/10/26 08:00:00", "01/10/26 08:02:00"] * 2,
                "Velocidade": [0, 40, 0, 60],
                "Ignição": ["Ligada"] * 4,
                "Evento": ["", "EXCESSO VELOCIDADE NO SECO", "", ""],
            }
        )

        comparativo = comparar_placas(df)

        self.assertEqual({item["placa"] for item in comparativo}, {"ABC1234", "XYZ5678"})
        self.assertEqual(next(item for item in comparativo if item["placa"] == "ABC1234")["excessos"], 1)
        self.assertEqual(comparar_placas(df[df["Placa"] == "ABC1234"]), [])

    def test_nao_inventa_limite_e_pareia_varias_viagens(self):
        df = pd.DataFrame(
            {
                "Data": [
                    "01/10/26 08:00:00",
                    "01/10/26 08:02:00",
                    "01/10/26 09:00:00",
                    "01/10/26 09:02:00",
                    "01/10/26 09:03:00",
                ],
                "Velocidade": [0, 40, 0, 50, 0],
                "Evento": ["INICIO DE VIAGEM", "FIM DE VIAGEM", "INICIO DE VIAGEM", "EXCESSO VELOCIDADE NO SECO", "FIM DE VIAGEM"],
            }
        )

        metricas = analisar_conducao(df)
        contexto = AgenteRefinamento._contexto_conducao(
            {**metricas, "excessos": {**metricas["excessos"], "locais": ["local privado"]}}
        )

        self.assertEqual(len(metricas["viagens"]), 2)
        self.assertIsNone(metricas["limite_velocidade"])
        self.assertEqual(metricas["excessos"]["quantidade"], 1)
        self.assertNotIn("locais", contexto["excessos"])
        self.assertNotIn("local privado", str(contexto))

    def test_identifica_eventos_de_faixa_amarela_e_tolerancia(self):
        metricas = analisar_conducao(
            pd.DataFrame(
                {
                    "Data": ["01/10/26 08:00:00", "01/10/26 08:02:00"],
                    "Velocidade": [30, 35],
                    "Evento": ["FAIXA AMARELA", "EXCEDE O TEMPO DE TOL. PARA PML"],
                }
            )
        )

        self.assertEqual(
            {evento["tipo"] for evento in metricas["eventos_principais"]},
            {"faixa_amarela", "tempo_tolerancia"},
        )

    def test_rejeita_csv_sem_colunas_e_arquivo_acima_do_limite_de_linhas(self):
        with self.assertRaisesRegex(ValueError, "mais de uma coluna"):
            carregar_arquivo(FileStorage(stream=BytesIO(b"arquivo invalido\nsem separador\n"), filename="invalido.csv"))

        conteudo = b"Placa;Velocidade\nABC1234;20\nABC1234;30\n"
        with patch.object(arquivos, "MAX_DATA_ROWS", 1):
            with self.assertRaisesRegex(ValueError, "excede o limite de 1"):
                carregar_arquivo(FileStorage(stream=BytesIO(conteudo), filename="grande.csv"))


if __name__ == "__main__":
    unittest.main()
