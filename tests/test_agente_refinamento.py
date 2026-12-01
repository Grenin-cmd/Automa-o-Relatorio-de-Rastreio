import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import agente_refinamento
from agente_refinamento import AgenteRefinamento


class AgenteRefinamentoTests(unittest.TestCase):
    def setUp(self):
        with agente_refinamento._REFINAMENTO_CACHE_LOCK:
            agente_refinamento._REFINAMENTO_CACHE.clear()

    def test_refinar_relatorio_aplica_regras_sem_ia(self):
        agente = AgenteRefinamento()
        relatorio = "Relatório de rastreamento\n\nEstá em Matriz desde 10:00 e saiu às 12:00."
        regras = [
            "Remova a frase 'saiu às 12:00'.",
            "Inclua a expressão 'permanência no ponto'.",
        ]

        with patch.object(agente, "_chamar_ia_com_fallback", return_value=None):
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

        with patch.object(agente, "_chamar_ia_com_fallback", return_value=None):
            resultado = agente.refinar_relatorio(relatorio, regras)

        self.assertEqual(resultado, "Parada em Centro de Distribuição Mart Minas às 12:00.")

        regra_com_aspas = ["Troque 'CD Mart Minas' por 'CDMM'."]
        with patch.object(agente, "_chamar_ia_com_fallback", return_value=None):
            resultado_com_aspas = agente.refinar_relatorio(relatorio, regra_com_aspas)

        self.assertEqual(resultado_com_aspas, "Parada em CDMM às 12:00.")

    def test_refinar_relatorio_envia_texto_com_regras_deterministicas_ja_aplicadas(self):
        agente = AgenteRefinamento()
        relatorio = "Parada em CD Mart Minas às 12:00."
        regra = ["Substitua CD Mart Minas por Centro de Distribuição Mart Minas."]

        with patch.object(agente, "_chamar_ia_com_fallback", return_value=None) as chamar_ia:
            agente.refinar_relatorio(relatorio, regra)

        prompt = chamar_ia.call_args.kwargs["prompt"]
        texto_original = prompt.split("TEXTO ORIGINAL:\n", 1)[1]
        self.assertIn("Centro de Distribuição Mart Minas", texto_original)
        self.assertNotIn("Parada em CD Mart Minas", texto_original)

    def test_chamada_gemini_faz_uma_unica_tentativa(self):
        agente = AgenteRefinamento()
        agente.google_key = "chave-de-teste"
        agente.openrouter_key = None
        resposta = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Resposta do modelo"))]
        )
        cliente = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=Mock(return_value=resposta)
                )
            )
        )

        with (
            patch.dict(os.environ, {"AI_ENABLED": "true"}),
            patch.object(agente_refinamento, "OpenAI", return_value=cliente) as criar_cliente,
            patch.object(agente_refinamento, "track_event"),
        ):
            resultado = agente._chamar_ia_com_fallback("Teste")

        self.assertEqual(resultado, "Resposta do modelo")
        self.assertEqual(
            [chamada.kwargs["model"] for chamada in cliente.chat.completions.create.call_args_list],
            ["gemini-3.5-flash"],
        )
        self.assertEqual(criar_cliente.call_count, 1)
        self.assertEqual(criar_cliente.call_args.kwargs["max_retries"], 0)

    def test_cota_esgotada_nao_dispara_nova_tentativa(self):
        agente = AgenteRefinamento()
        agente.google_key = "chave-de-teste"
        agente.openrouter_key = None
        erro_cota = RuntimeError("Quota exceeded")
        erro_cota.status_code = 429
        cliente = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(create=Mock(side_effect=[erro_cota, RuntimeError("Ollama indisponível")]))
            )
        )

        with (
            patch.dict(os.environ, {"AI_ENABLED": "true"}),
            patch.object(agente_refinamento, "OpenAI", return_value=cliente),
            patch.object(agente_refinamento, "track_event"),
        ):
            resultado = agente._chamar_ia_com_fallback("Teste")

        self.assertIsNone(resultado)
        self.assertEqual(
            [chamada.kwargs["model"] for chamada in cliente.chat.completions.create.call_args_list],
            ["gemini-3.5-flash"],
        )

    def test_ia_desativada_nao_tenta_provedor_mesmo_com_chave(self):
        agente = AgenteRefinamento()
        agente.google_key = "chave-de-teste"
        with (
            patch.dict(os.environ, {"AI_ENABLED": "false"}),
            patch.object(agente_refinamento, "OpenAI") as criar_cliente,
        ):
            resultado = agente._chamar_ia_com_fallback("Teste")

        self.assertIsNone(resultado)
        self.assertEqual(agente.last_error, "disabled")
        criar_cliente.assert_not_called()

    def test_cache_refinamento_depende_do_contexto_e_force_regera(self):
        agente = AgenteRefinamento()
        relatorio = "Relatório de rastreamento\n\n- Chegou em Cliente às 10:00."
        regras = ["Substitua Cliente por Loja."]
        with patch.object(agente, "_chamar_ia_com_fallback", side_effect=["refinado A", "refinado B", "refinado C"]) as chamada:
            primeiro = agente.refinar_relatorio(relatorio, regras, "ABC1234|200")
            cacheado = agente.refinar_relatorio(relatorio, regras, "ABC1234|200")
            houve_cache = agente.last_cache_hit
            outro_parametro = agente.refinar_relatorio(relatorio, regras, "ABC1234|300")
            regerado = agente.refinar_relatorio(relatorio, regras, "ABC1234|200", force=True)

        self.assertEqual(primeiro, "refinado A")
        self.assertEqual(cacheado, primeiro)
        self.assertTrue(houve_cache)
        self.assertEqual(outro_parametro, "refinado B")
        self.assertEqual(regerado, "refinado C")
        self.assertEqual(chamada.call_count, 3)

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
