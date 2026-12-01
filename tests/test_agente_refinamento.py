import unittest

import agente_refinamento
from agente_refinamento import AgenteRefinamento


class AgenteRefinamentoTests(unittest.TestCase):
    def test_refinar_relatorio_aplica_regras_sem_ia(self):
        agente = AgenteRefinamento()
        relatorio = "Relatório de rastreamento\n\nEstá em Matriz desde 10:00 e saiu às 12:00."
        regras = [
            "Remova a frase 'saiu às 12:00'.",
            "Inclua a expressão 'permanência no ponto'.",
        ]

        resultado = agente.refinar_relatorio(relatorio, regras)

        self.assertIn("permanência no ponto", resultado.lower())
        self.assertNotIn("saiu às 12:00", resultado.lower())

    def test_refinar_relatorio_preserva_texto_quando_nao_ha_regras(self):
        agente = AgenteRefinamento()
        relatorio = "Relatório de rastreamento\n\nEstá em CD desde 10:00."

        resultado = agente.refinar_relatorio(relatorio, [])

        self.assertEqual(resultado, relatorio)

    def test_regra_substitua_troca_pelo_novo_texto(self):
        agente = AgenteRefinamento()
        resultado = agente._aplicar_regras_local(
            "Chegou no CD Matriz às 10:00.", ["Substitua 'CD Matriz' por 'Centro de Distribuição'."]
        )
        self.assertEqual(resultado, "Chegou no Centro de Distribuição às 10:00.")

    def test_regra_substitua_sem_novo_texto_nao_apaga(self):
        agente = AgenteRefinamento()
        texto = "Chegou no CD Matriz às 10:00."
        self.assertEqual(agente._aplicar_regras_local(texto, ["Troque 'CD Matriz'."]), texto)

    def test_regra_sem_aspas_nao_e_colada_no_relatorio(self):
        # Antes, "Inclua ..." sem aspas colava o texto da própria regra no relatório.
        agente = AgenteRefinamento()
        texto = "Chegou no CD às 10:00."
        self.assertEqual(agente._aplicar_regras_local(texto, ["Inclua o horário de saída quando houver."]), texto)
    def test_refinar_relatorio_aplica_substituicao_local_com_e_sem_aspas(self):
        agente = AgenteRefinamento()
        relatorio = "Parada em CD Mart Minas às 12:00."
        regras = [
            "Substitua CD Mart Minas por Centro de Distribuição Mart Minas.",
        ]

        resultado = agente.refinar_relatorio(relatorio, regras)

        self.assertEqual(resultado, "Parada em Centro de Distribuição Mart Minas às 12:00.")

        regra_com_aspas = ["Troque 'CD Mart Minas' por 'CDMM'."]
        resultado_com_aspas = agente.refinar_relatorio(relatorio, regra_com_aspas)

        self.assertEqual(resultado_com_aspas, "Parada em CDMM às 12:00.")

    def test_resumo_auditoria_sem_ia(self):
        texto = AgenteRefinamento.gerar_resumo_auditoria(
            {"total_planejado": 20, "total_executado": 12, "total_nao_executado": 6, "total_sem_geolocalizacao": 2})
        self.assertIn("12 de 20", texto)
        self.assertIn("6 ponto(s)", texto)
        self.assertIn("abaixo do esperado", texto)
        self.assertIsNone(AgenteRefinamento.gerar_resumo_auditoria({}))

    def test_modulo_nao_depende_de_ia_generativa(self):
        import pathlib
        codigo = pathlib.Path(agente_refinamento.__file__).read_text(encoding="utf-8").lower()
        self.assertNotIn("openai", codigo)
        self.assertNotIn("gemini", codigo)

    def test_regras_locais_preservam_paragrafos_do_relatorio(self):
        agente = AgenteRefinamento()
        texto = "Relatório de rastreamento\n========================\n\n- Chegou em CD às 10:00."
        resultado = agente.aplicar_regras_locais(
            texto,
            ["Substitua CD por Centro de Distribuição."],
        )

        self.assertIn("\n========================\n\n", resultado)
        self.assertIn("- Chegou em Centro de Distribuição", resultado)


if __name__ == "__main__":
    unittest.main()
