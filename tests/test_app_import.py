import unittest
from io import BytesIO
import os
import tempfile
import uuid
from unittest.mock import Mock, patch

import app
import pandas as pd


class AppImportTests(unittest.TestCase):
    def test_app_importa_sem_erro(self):
        self.assertIsNotNone(app.app)
        self.assertTrue(hasattr(app, "_VEICULOS_SERVICE"))

    def test_metadados_sidebar_reutiliza_motorista_e_datas_do_dataframe(self):
        dataframe = pd.DataFrame(
            {
                "Placa": ["ABC1234", "XYZ9876", "ABC1234"],
                "Motorista": ["Ana Souza", None, "Ana Souza"],
                "Data/Hora": ["01/10/2026 08:00", "02/10/2026 09:00", "02/10/2026 10:00"],
            }
        )

        nomes, periodo = app._metadados_sidebar(dataframe, "Placa")

        self.assertEqual(nomes, {"ABC1234": "Ana Souza"})
        self.assertEqual(periodo, "01/10/2026–02/10/2026")

    def test_cache_dataframe_evitar_reprocessar_arquivo_identico(self):
        conteudo = f"Placa,Velocidade\nABC1234,{uuid.uuid4().int % 100}\n".encode()
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as arquivo:
            arquivo.write(conteudo)
            caminho = arquivo.name
        try:
            with patch.object(app, "carregar_arquivo", wraps=app.carregar_arquivo) as carregar:
                primeiro = app._carregar_arquivo_cacheado(caminho)
                segundo = app._carregar_arquivo_cacheado(caminho)
            self.assertEqual(carregar.call_count, 1)
            self.assertTrue(primeiro.equals(segundo))
        finally:
            os.unlink(caminho)

    def test_cache_analisador_reutiliza_instancia_por_pois_e_tolerancia(self):
        analisadores = [object(), object(), object()]
        with (
            patch.object(app, "_ANALYZER_CACHE", app.OrderedDict()),
            patch.object(app, "_POIS_CACHE", []),
            patch.object(app, "_POIS_CACHE_REVISION", 0),
            patch.object(app, "RastreamentoAnalyzer", side_effect=analisadores) as criar,
        ):
            primeiro = app._get_rastreamento_analyzer([], 200)
            segundo = app._get_rastreamento_analyzer([], 200)
            terceiro = app._get_rastreamento_analyzer([], 250)
            app._invalidar_cache_pois()
            quarto = app._get_rastreamento_analyzer([], 200)

            self.assertIs(segundo, primeiro)
            self.assertIsNot(terceiro, primeiro)
            self.assertIsNot(quarto, primeiro)
            self.assertEqual(criar.call_count, 3)

    def test_login_identifica_usuario_exibe_erro_acessivel_e_controles_de_senha(self):
        cliente = app.app.test_client()

        resposta_inicial = cliente.get("/login")
        html_inicial = resposta_inicial.get_data(as_text=True)
        self.assertEqual(resposta_inicial.status_code, 200)
        self.assertIn('<label for="nome">Usuário</label>', html_inicial)
        self.assertIn('name="nome" type="text" autocomplete="username"', html_inicial)
        self.assertIn('name="senha" type="password" autocomplete="current-password"', html_inicial)
        self.assertIn('aria-label="Mostrar senha"', html_inicial)
        self.assertIn("Entrando...", html_inicial)

        resposta_erro = cliente.post("/login", data={"nome": "usuario-inexistente", "senha": "incorreta"})
        html_erro = resposta_erro.get_data(as_text=True)
        self.assertEqual(resposta_erro.status_code, 200)
        self.assertIn('role="alert" aria-live="assertive"', html_erro)
        self.assertIn("Nome ou senha inválidos.", html_erro)

    def test_resumo_renderiza_todas_as_placas_em_texto_simples(self):
        with app.app.test_request_context("/"):
            html = app.render_template(
                "index.html",
                report=None,
                placa_escolhida="ABC1234",
                raio_suspeita=200,
                paradas_suspeitas=[],
                timeline_eventos=[],
                placas=["ABC1234"],
                file_name="teste.csv",
                resumo_geral="ABC1234: teste de resumo",
                posicoes_placas={},
                docx_available=False,
                ia_disponivel=False,
            )

        self.assertIn("Resumo de Todas as Placas", html)
        self.assertIn('<div class="summary-item">ABC1234: teste de resumo</div>', html)
        self.assertNotIn("<ul class=\"summary-paper\"", html)
        self.assertNotIn("📍", html)
        self.assertIn("Refinamento por IA indisponível. O resumo original continua disponível.", html)
        self.assertIn('id="btnAlternarResumo" class="btn btn-secondary" hidden', html)
        self.assertIn('id="btnRegerarResumo" class="btn btn-secondary" hidden', html)
        self.assertIn("[hidden] { display: none !important; }", html)
        self.assertNotIn("AI_ENABLED", html)

    def test_formulario_preserva_acao_ao_desabilitar_botoes(self):
        with app.app.test_request_context("/?feature=analysis"):
            html = app.render_template(
                "index.html",
                report=None,
                placa_escolhida="ABC1234",
                raio_suspeita=200,
                paradas_suspeitas=[],
                timeline_eventos=[],
                placas=["ABC1234"],
                file_name="teste.csv",
                resumo_geral=None,
                docx_available=False,
                ia_disponivel=False,
            )

        self.assertIn("actionInput.name = event.submitter.name;", html)
        self.assertIn("actionInput.value = event.submitter.value;", html)
        self.assertIn('name="action" value="summary" class="btn btn-secondary">Resumo Consolidado</button>', html)

    def test_resumo_consolidado_inclui_17_placas_em_ordem_alfabetica(self):
        placas = [f"ABC{numero:04d}" for numero in range(17)]
        df = pd.DataFrame(
            {
                "Placa": list(reversed(placas)),
                "Nome Motorista": [
                    "Leandro Oliveira" if placa == "ABC0005" else None
                    for placa in reversed(placas)
                ],
            }
        )
        analyzer = Mock()
        analyzer.gerar_relatorio.return_value = "Nenhum evento relevante detectado."
        with (
            patch.object(app, "_get_rastreamento_analyzer", return_value=analyzer),
            patch.object(app, "_get_regras_ativas", return_value=[]),
            patch.object(app.agente_ia, "aplicar_regras_locais", side_effect=lambda texto, _regras: texto),
        ):
            resumo = app._gerar_resumo_geral_placas(df, [])

        linhas = [linha for linha in resumo.splitlines() if linha.strip()]
        self.assertEqual(len(linhas), 17)
        self.assertEqual([linha.split(":", 1)[0].split()[0] for linha in linhas], sorted(placas))
        self.assertIn("ABC0005 Leandro Oliveira: Nenhum evento relevante detectado.", linhas)
        self.assertEqual(analyzer.gerar_relatorio.call_count, 17)

    def test_frases_do_resumo_preservam_os_padroes_historicos(self):
        casos = [
            ("RFW-6J70", "Está na matriz desde 00:55.", "", "RFW-6J70: Está na matriz desde 00:55."),
            (
                "RMV-5A55",
                "Está na residência do Leandro Oliveira desde 04:10. Saiu às 05:36.",
                "Leandro Oliveira",
                "RMV-5A55 Leandro Oliveira: Saída da residência as 05:36.",
            ),
            ("SEO-6A91", "Está na residência do Marcelo Claudino.", "Marcelo Claudino", "SEO-6A91 Marcelo Claudino: Está na residência."),
            (
                "TZM-4E88",
                "Parada sem POI identificado desde 04:10.",
                "",
                "TZM-4E88: Parada sem POI identificado desde 04:10.",
            ),
            ("RTL-6H62", "Nenhum evento relevante detectado.", "", "RTL-6H62: Nenhum evento relevante detectado."),
        ]
        for placa, texto, nome, esperado in casos:
            with self.subTest(placa=placa):
                self.assertEqual(app._formatar_linha_resumo(placa, texto, nome), esperado)

    def test_analisar_placa_gera_situacao_apenas_para_placa_selecionada(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        df = pd.DataFrame(
            {
                "Placa": ["ABC1234", "DEF5678"],
                "Data": ["01/10/2026 10:00:00", "01/10/2026 10:00:00"],
                "Velocidade": [0, 0],
                "POI": ["", ""],
            }
        )
        with tempfile.NamedTemporaryFile(suffix=".csv") as arquivo:
            cliente = app.app.test_client()
            with cliente.session_transaction() as sessao:
                sessao["usuario_id"] = usuario["id"]
                sessao["uploaded_file_path"] = arquivo.name
                sessao["uploaded_file_name"] = "teste.csv"

            with (
                patch.object(app, "_carregar_arquivo_cacheado", return_value=df),
                patch.object(app, "_get_saved_pois", return_value=[]),
                patch.object(app, "_find_missing_poi_rows", return_value=([], [])),
                patch.object(app, "_get_regras_ativas", return_value=[]),
                patch.object(app.agente_ia, "aplicar_regras_locais", side_effect=lambda texto, _regras: texto),
                patch.object(app, "_gerar_situacao_placa", return_value="Relatório da placa selecionada.") as gerar,
            ):
                resposta = cliente.post(
                    "/?feature=analysis",
                    data={"placa": "DEF5678", "action": "analyze"},
                )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(gerar.call_count, 1)
        placas_processadas = gerar.call_args.args[1]["Placa"].unique().tolist()
        self.assertEqual(placas_processadas, ["DEF5678"])

    def test_acao_resumo_consolidado_entrega_o_dataframe_completo(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        placas = [f"ABC{numero:04d}" for numero in range(17)]
        df = pd.DataFrame(
            {
                "Placa": placas,
                "Data": ["01/10/2026 10:00:00"] * len(placas),
                "Velocidade": [0] * len(placas),
                "POI": [""] * len(placas),
            }
        )
        resumo_gerado = "\n\n".join(f"{placa}: Nenhum evento relevante detectado." for placa in placas)
        with tempfile.NamedTemporaryFile(suffix=".csv") as arquivo:
            cliente = app.app.test_client()
            with cliente.session_transaction() as sessao:
                sessao["usuario_id"] = usuario["id"]
                sessao["uploaded_file_path"] = arquivo.name
                sessao["uploaded_file_name"] = "teste.csv"

            with (
                patch.object(app, "_carregar_arquivo_cacheado", return_value=df),
                patch.object(app, "_get_saved_pois", return_value=[]),
                patch.object(app, "_find_missing_poi_rows", return_value=([], [])),
                patch.object(app, "_gerar_resumo_geral_placas", return_value=resumo_gerado) as gerar_resumo,
            ):
                resposta = cliente.post(
                    "/?feature=analysis",
                    data={"placa": "ABC0000", "action": "summary"},
                )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(gerar_resumo.call_count, 1)
        placas_processadas = gerar_resumo.call_args.args[0]["Placa"].tolist()
        self.assertEqual(placas_processadas, placas)
        self.assertEqual(resposta.get_data(as_text=True).count('class="summary-item"'), 17)

    def test_painel_de_conducao_renderiza_graficos_e_chat(self):
        metricas = {
            "registros": 2,
            "velocidade_media": 37.5,
            "velocidade_media_movimento": 37.5,
            "velocidade_media_geral": 37.5,
            "velocidade_maxima": 40.0,
            "mudancas_faixa": 0,
            "campos_disponiveis": ["velocidade", "faixa"],
            "faixas": [{"label": "2", "value": 2}],
            "tipos_direcao": [],
            "eventos": [],
            "rastreios_agrupados": 0,
            "resumo_viagem": None,
            "viagens": [],
            "tempos": None,
            "excessos": None,
            "eventos_principais": [],
            "distribuicao_velocidade": [],
            "visitas_poi": [],
            "visitas_poi_por_data": [],
            "trajeto_mapa": [],
            "coordenadas_disponiveis": False,
            "limite_velocidade": None,
            "comparativo_placas": [],
            "velocidade_series": [
                {
                    "label": "08:00",
                    "value": 35.0,
                    "timestamp": "01/10/2026 08:00:00",
                    "latitude": -23.5505,
                    "longitude": -46.6333,
                }
            ],
            "pico_velocidade": {
                "label": "08:00",
                "value": 35.0,
                "timestamp": "01/10/2026 08:00:00",
                "latitude": -23.5505,
                "longitude": -46.6333,
            },
            "recomendacoes": ["Avaliar dados adicionais de telemática."],
        }
        with app.app.test_request_context("/?feature=analysis"):
            html = app.render_template(
                "index.html",
                report=None,
                placa_escolhida="ABC1234",
                raio_suspeita=200,
                paradas_suspeitas=[],
                timeline_eventos=[],
                placas=["ABC1234"],
                motoristas_por_placa={"ABC1234": "Ana Souza"},
                data_arquivo="01/10/2026",
                file_name="teste.csv",
                resumo_geral=None,
                posicoes_placas={},
                docx_available=False,
                conducao_analysis=metricas,
            )

        self.assertIn("chartVelocidade", html)
        self.assertIn("chartFaixas", html)
        self.assertIn("Distribuição por faixa", html)
        self.assertIn("data-driving-tab=\"resumo\"", html)
        self.assertIn("<template data-driving-content>", html)
        self.assertIn("chartVelocidadeMini", html)
        self.assertIn("Exportar relatório completo (PDF)", html)
        self.assertIn("drive-speed-card", html)
        self.assertIn("Assistente de condução", html)
        self.assertIn("Analisar condução", html)
        self.assertIn('role="combobox"', html)
        self.assertIn('role="listbox"', html)
        self.assertIn('href="/?feature=analysis" class="active" aria-current="page"', html)
        self.assertIn('href="/auditoria_roteiro" class=""', html)
        self.assertIn('data-driver="Ana Souza"', html)
        self.assertIn("Arquivo: teste.csv", html)
        self.assertIn("1 placa · 01/10/2026", html)
        self.assertIn("Parâmetros · tolerância 200 m", html)
        self.assertIn("Distância máxima do ponto cadastrado", html)
        self.assertIn("pointermove", html)
        self.assertIn("drive-overview", html)
        self.assertIn("drive-event-lanes", html)
        self.assertIn("Pico de velocidade", html)
        self.assertIn("Ver dados em tabela", html)
        self.assertIn("selecionarJanelaVelocidade", html)
        self.assertIn("Sem registros", html)
        self.assertIn("data-event-filter", html)
        self.assertIn("section-skeleton", html)
        self.assertIn("setPointerCapture", html)
        self.assertIn("rgba(109, 40, 217, 0.14)", html)
        self.assertIn(".drive-hover-info.is-visible { display: block; }", html)
        self.assertIn("hoverInfo.classList.remove('is-visible')", html)
        self.assertIn("Abrir no Google Maps", html)
        self.assertIn("hoverInfo.id = 'hoverVelocidade'", html)
        self.assertIn("hoverInfo.setAttribute('aria-live', 'polite')", html)
        self.assertIn('action="/api/conducao/chat" method="post"', html)
        self.assertIn("credentials: 'same-origin'", html)
        self.assertIn("contentType.includes('application/json')", html)

    def test_chat_sem_sessao_retorna_erro_json_em_vez_de_redirecionar(self):
        resposta = app.app.test_client().post(
            "/api/conducao/chat",
            json={"pergunta": "Qual foi a velocidade média?", "placa": "ABC1234"},
        )

        self.assertEqual(resposta.status_code, 401)
        self.assertEqual(resposta.mimetype, "application/json")
        self.assertIn("sessão expirou", resposta.get_json()["erro"].lower())

    def test_lista_de_pois_e_carregada_paginada_sob_demanda(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]
        pagina = cliente.get("/api/pois?page=1")
        self.assertEqual(pagina.status_code, 200)
        self.assertLessEqual(len(pagina.get_json()["items"]), 50)
        painel = cliente.get("/?feature=analysis")
        self.assertEqual(painel.status_code, 200)
        self.assertNotIn('class="poi-row"', painel.get_data(as_text=True))

    def test_obter_posicoes_placas_aceita_lat_lon_reais(self):
        df = app.pd.DataFrame({
            "Placa": ["ABC1234", "ABC1234"],
            "Latitude": ["-23.5505", "-23.5600"],
            "Longitude": ["-46.6333", "-46.6400"],
        })

        self.assertEqual(app._obter_posicoes_placas(df)["ABC1234"], (-23.56, -46.64))

    def test_chat_consulta_somente_veiculo_do_arquivo_da_sessao(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".csv", delete=False) as arquivo:
            arquivo.write("Placa,Velocidade,Faixa\nABC1234,35,2\nABC1234,40,2\n")
            caminho = arquivo.name

        try:
            cliente = app.app.test_client()
            with cliente.session_transaction() as sessao:
                sessao["usuario_id"] = usuario["id"]
                sessao["uploaded_file_path"] = caminho
            with patch.object(app.agente_ia, "responder_chat_conducao", return_value="A faixa 2 predominou."):
                resposta = cliente.post(
                    "/api/conducao/chat",
                    json={"pergunta": "Qual faixa foi mais usada?", "placa": "ABC1234"},
                )
            self.assertEqual(resposta.status_code, 200)
            self.assertEqual(resposta.get_json()["resposta"], "A faixa 2 predominou.")
        finally:
            os.unlink(caminho)

    def test_chat_retorna_fallback_local_se_modelo_ia_falhar(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".csv", delete=False) as arquivo:
            arquivo.write("Placa,Velocidade,Faixa\nABC1234,35,2\nABC1234,40,2\n")
            caminho = arquivo.name

        try:
            cliente = app.app.test_client()
            with cliente.session_transaction() as sessao:
                sessao["usuario_id"] = usuario["id"]
                sessao["uploaded_file_path"] = caminho
            with patch.object(app.agente_ia, "_chamar_ia_com_fallback", return_value=None):
                resposta = cliente.post(
                    "/api/conducao/chat",
                    json={"pergunta": "Qual faixa foi mais usada?", "placa": "ABC1234"},
                )

            self.assertEqual(resposta.status_code, 200)
            texto = resposta.get_json()["resposta"]
            self.assertIn("IA indisponível", texto)
            self.assertIn("faixa mais registrada foi 2", texto)
        finally:
            os.unlink(caminho)

    def test_regras_salvas_sao_aplicadas_ao_relatorio_sem_resposta_da_ia(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]
        with (
            patch.object(
                app,
                "_get_regras_ativas",
                return_value=[{"descricao": "Substitua CD Mart Minas por Centro de Distribuição Mart Minas."}],
            ),
            patch.object(app.RastreamentoAnalyzer, "gerar_relatorio", return_value="Parada em CD Mart Minas."),
            patch.object(app.agente_ia, "_chamar_ia_com_fallback", return_value=None),
            patch.object(app.agente_ia, "refinar_relatorio") as refinar,
        ):
            resposta = cliente.post(
                "/?feature=analysis",
                data={
                    "arquivo": (
                        BytesIO(b"Placa,Latitude,Longitude,Velocidade\nABC1234,-23.5,-46.6,0\n"),
                        "telemetria.csv",
                    ),
                    "placa": "ABC1234",
                    "action": "analyze",
                },
                content_type="multipart/form-data",
            )

        html = resposta.get_data(as_text=True)
        self.assertEqual(resposta.status_code, 200)
        self.assertIn("Parada em Centro de Distribuição Mart Minas.", html)
        self.assertIn('id="relatorioResultado" class="report-paper"', html)
        self.assertIn("Refinar com IA (pode consumir créditos)", html)
        self.assertNotIn("Gerando refinamento com IA", html)
        refinar.assert_not_called()

    def test_botao_de_analise_monta_painel_a_partir_da_planilha(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]
        with (
            patch.dict(os.environ, {"AI_ENABLED": "false"}),
            patch.object(
                app.agente_ia,
                "gerar_recomendacoes_conducao",
                return_value=["Planejar as mudanças de faixa."],
            ),
        ):
            resposta = cliente.post(
                "/?feature=analysis",
                data={
                    "arquivo": (
                        BytesIO(b"Placa,Data/Hora,Velocidade,Faixa\nABC1234,2026-10-01 08:00:00,35,2\n"),
                        "telemetria.csv",
                    ),
                    "placa": "ABC1234",
                    "action": "driving",
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(resposta.status_code, 200)
        html = resposta.get_data(as_text=True)
        self.assertIn("chartVelocidade", html)
        self.assertIn("data-ai-enabled=\"false\"", html)
        self.assertIn("fetch('/api/conducao/recomendacoes'", html)
        self.assertIn("Sem dados suficientes para destacar melhorias locais.", html)
        self.assertNotIn("Gerar recomendações com IA (pode consumir créditos)", html)
        self.assertIn("Recomendações calculadas localmente", html)
        self.assertNotIn("carregarRecomendacoes();", html)
        with cliente.session_transaction() as sessao:
            caminho = sessao.get("uploaded_file_path")
        if caminho and os.path.exists(caminho):
            os.unlink(caminho)

    def test_api_recomendacoes_conducao_aceita_chamada_solicitada(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]
        with (
            patch.dict(os.environ, {"AI_ENABLED": "true"}),
            patch.object(app.agente_ia, "google_key", "chave-de-teste"),
            patch.object(app.agente_ia, "gerar_recomendacoes_conducao", return_value=["Planejar as mudanças de faixa."]) as gerar,
        ):
            resposta = cliente.post(
                "/api/conducao/recomendacoes",
                json={"metricas": {"registros": 1, "velocidade_maxima": 35, "recomendacoes": []}},
            )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.get_json()["recomendacoes"], ["Planejar as mudanças de faixa."])
        gerar.assert_called_once()

    def test_api_recomendacoes_nao_chama_ia_quando_ai_disabled(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]
        with (
            patch.dict(os.environ, {"AI_ENABLED": "false"}),
            patch.object(app.agente_ia, "google_key", "chave-de-teste"),
            patch.object(app.agente_ia, "gerar_recomendacoes_conducao") as gerar,
        ):
            resposta = cliente.post(
                "/api/conducao/recomendacoes",
                json={"metricas": {"registros": 1, "velocidade_maxima": 35, "recomendacoes": []}},
            )

        self.assertEqual(resposta.status_code, 503)
        self.assertIn("IA desativada", resposta.get_json()["erro"])
        gerar.assert_not_called()

    def test_api_refinar_relatorio_exige_ai_ativada_e_usa_cache_depois_do_clique(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]

        with (
            patch.dict(os.environ, {"AI_ENABLED": "false"}),
            patch.object(app.agente_ia, "google_key", "chave-de-teste"),
            patch.object(app.agente_ia, "refinar_relatorio") as refinar,
        ):
            desativada = cliente.post(
                "/api/refinar_relatorio",
                json={"relatorio": "Relatório de rastreamento\n- Parada em Cliente."},
            )
        self.assertEqual(desativada.status_code, 503)
        refinar.assert_not_called()

        with (
            patch.dict(os.environ, {"AI_ENABLED": "true"}),
            patch.object(app.agente_ia, "google_key", "chave-de-teste"),
            patch.object(app.agente_ia, "refinar_relatorio", return_value="Relatório refinado.") as refinar,
        ):
            solicitada = cliente.post(
                "/api/refinar_relatorio",
                json={
                    "relatorio": "Relatório de rastreamento\n- Parada em Cliente.",
                    "context": "sha256-arquivo|ABC1234|200",
                },
            )

        self.assertEqual(solicitada.status_code, 200)
        self.assertEqual(solicitada.get_json()["relatorio"], "Relatório refinado.")
        refinar.assert_called_once()

    def test_api_resumo_auditoria_nao_chama_ia_quando_desativada(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]
        with (
            patch.dict(os.environ, {"AI_ENABLED": "false"}),
            patch.object(app.agente_ia, "google_key", "chave-de-teste"),
            patch.object(app.agente_ia, "gerar_resumo_auditoria") as gerar,
        ):
            resposta = cliente.post(
                "/api/auditoria/resumo_ia",
                json={"estatisticas": {"total_planejado": 5, "total_executado": 4}},
            )

        self.assertEqual(resposta.status_code, 503)
        gerar.assert_not_called()

    def test_analise_de_conducao_carrega_timeline_e_paradas_uma_vez(self):
        conn = app._get_db_connection()
        try:
            usuario = conn.execute("SELECT id FROM usuarios WHERE nome = 'Victor'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(usuario)

        cliente = app.app.test_client()
        with cliente.session_transaction() as sessao:
            sessao["usuario_id"] = usuario["id"]

        arquivo_csv = (
            b"Placa,Data/Hora,Velocidade,Faixa\n"
            b"ABC1234,2026-10-01 08:00:00,0,1\n"
            b"ABC1234,2026-10-01 08:10:00,0,1\n"
            b"ABC1234,2026-10-01 08:20:00,0,1\n"
        )
        detectar_paradas = app._find_missing_poi_rows
        with (
            patch.object(app, "_get_saved_pois", return_value=[]),
            patch.object(app, "carregar_arquivo", wraps=app.carregar_arquivo) as carregar_arquivo_mock,
            patch.object(app, "_find_missing_poi_rows", wraps=detectar_paradas) as detectar_paradas_mock,
            patch.object(
                app.agente_ia,
                "gerar_recomendacoes_conducao",
                return_value=["Avaliar a condução com os dados disponíveis."],
            ),
        ):
            resposta = cliente.post(
                "/?feature=analysis",
                data={
                    "arquivo": (BytesIO(arquivo_csv), "telemetria.csv"),
                    "placa": "ABC1234",
                    "action": "driving",
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(resposta.status_code, 200)
        html = resposta.get_data(as_text=True)
        self.assertIn("chartVelocidade", html)
        self.assertIn("Parada fora da base", html)
        self.assertIn("Paradas Não Cadastradas (1)", html)
        self.assertIn("ABC1234", html)
        self.assertEqual(carregar_arquivo_mock.call_count, 1)
        self.assertEqual(detectar_paradas_mock.call_count, 1)

        with cliente.session_transaction() as sessao:
            caminho = sessao.get("uploaded_file_path")
        if caminho and os.path.exists(caminho):
            os.unlink(caminho)


if __name__ == "__main__":
    unittest.main()
