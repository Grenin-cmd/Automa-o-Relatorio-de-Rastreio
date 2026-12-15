"""Análise de rastreamento (página inicial), exportação Word e upload pelo leitor universal."""
from __future__ import annotations

import os
import tempfile
from io import BytesIO

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, session, url_for

from adaptador_compatibilidade import AdaptadorParaRastreamento
from analisador_rastreio import RastreamentoAnalyzer
from leitor_universal import ler_rastreamento

bp = Blueprint("analise", __name__)
from analise import DOCX_DISPONIVEL, find_suspicious_stops, gerar_resumo_geral_placas, gerar_timeline_viagem, gerar_word_bytes, obter_posicoes_placas, parse_poi_dataframe
from mensagem_saidas import unidades
import registro
from mensagem_saidas.constantes import LIMITE_VELOCIDADE_KMH
from mensagem_saidas.leitura import FormatoSSDesconhecido, ler_exportacao_ss
from mensagem_saidas.regras import montar_mensagem, montar_texto
from arquivos import carregar_arquivo, salvar_upload
from banco import (habitos_da_placa, registrar_habitos, regras_da_mensagem, regras_do_relatorio, get_saved_pois, hoteis_conhecidos, nomes_por_placa, residencias_conhecidas,
                   salvar_historico, salvar_residencias, save_saved_pois)
from mensagem_saidas import perguntas
from mensagem_saidas.painel import painel_frota, painel_placa
from mensagem_saidas.supervisores import montar_mensagem_supervisores, montar_texto_supervisores, residencias_da_planilha
from rotas.comum import agente_ia, cleanup_cached_file, login_required, usuario_atual
from utils import resolver_coluna


ABAS = ("mensagem", "supervisores", "painel", "relatorio", "linha", "paradas", "mapa")
_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def arquivo_atual() -> str | None:
    caminho = session.get("uploaded_file_path")
    return caminho if caminho and os.path.exists(caminho) else None


def resultado_mensagem(caminho: str | None):
    """Mensagem do dia da planilha atual, ou None se não for uma exportação da SS."""
    if not caminho:
        return None
    try:
        return aplicar_regras_mensagem(montar_mensagem(ler_exportacao_ss(caminho), unidades.locais_atuais()[0]))
    except FormatoSSDesconhecido:
        return None   # planilha de outro fornecedor: as outras abas continuam
    except Exception as exc:
        registro.erro(f"Mensagem do dia: falha ao montar a partir de {os.path.basename(caminho)}", exc)
        return None


def _aprendizado_do_historico(sem_o_dia=None):
    """Aprendizado com o Histórico; `sem_o_dia`: deixa de fora o próprio dia da mensagem (as correções
    de hoje são restauradas à parte e não podem servir de prova para elas mesmas)."""
    from banco import listar_historico, sugestoes_ignoradas
    from mensagem_saidas.aprendizado import analisar
    historicos = [(t, r) for t in ("carretas", "supervisores") for r in listar_historico(t) if r["data"] != sem_o_dia]
    return analisar(historicos, sugestoes_ignoradas())


def correcoes_aprendidas() -> list:
    """Trocas que você costuma fazer numa placa e num lugar (menos as desativadas)."""
    try:
        return _aprendizado_do_historico().sugestoes
    except Exception as exc:
        registro.erro("Aprendizado: falha ao ler as correções", exc)
        return []


def _pedir_conferencia(res, placa: str, texto: str) -> None:
    conf = getattr(res, "confianca", {}).get(placa)
    if conf is not None:
        from mensagem_saidas.confianca import LIMITE_CONFIRA
        conf.valor = min(conf.valor, LIMITE_CONFIRA - 0.01)
        conf.motivos.insert(0, texto)
    alertas = getattr(res, "alertas", None)
    if alertas is not None:
        alertas[placa] = (texto + " " + alertas[placa]) if placa in alertas else texto


def aplicar_regras_mensagem(res):
    """Correções aprendidas (só na placa e no lugar em que você corrigiu) + Regras de texto da categoria
    "Mensagem do dia". Mudanças de situação que você já fez ali viram um "Confira"."""
    if res is None:
        return res
    antes = dict(res.linhas)
    from mensagem_saidas.aprendizado import aplicar_aprendidas, avisos_para
    try:
        ap = _aprendizado_do_historico(getattr(res, "data_mensagem", None))
    except Exception as exc:
        registro.erro("Aprendizado: falha ao ler as correções", exc)
        ap = None
    lugares = getattr(res, "lugares", None) or {}
    if ap is not None:
        for placa, textos in aplicar_aprendidas(res.linhas, ap.sugestoes, lugares).items():
            if getattr(res, "explicacoes", None) is not None:
                res.explicacoes.setdefault(placa, []).extend(textos)
        for placa, texto in avisos_para(res.linhas, ap.avisos, lugares).items():
            _pedir_conferencia(res, placa, texto)
            if getattr(res, "explicacoes", None) is not None:
                res.explicacoes.setdefault(placa, []).append(texto)
    regras = regras_da_mensagem()
    if not regras or not agente_ia:
        res.originais = {p: t for p, t in antes.items() if res.linhas.get(p) != t}
        return res
    for placa, linha in list(res.linhas.items()):
        nova = agente_ia.aplicar_regras_locais(linha, regras)
        if nova and nova != linha:
            res.linhas[placa] = nova
            if getattr(res, "explicacoes", None) is not None:
                res.explicacoes.setdefault(placa, []).append("Ajustada pelas Regras de texto (Mensagem do dia).")
    res.originais = {p: t for p, t in antes.items() if res.linhas.get(p) != t}
    return res


def _limite_da_placa(caminho: str, placa: str) -> float:
    """95 km/h (carretas) ou 110 km/h (carros dos supervisores), pela planilha da SS ou pelo vínculo."""
    try:
        from mensagem_saidas.painel import limite_velocidade
        df = ler_exportacao_ss(caminho)
        return limite_velocidade(df[df["placa"] == placa])
    except Exception:
        return float(LIMITE_VELOCIDADE_KMH)


def _eh_planilha_dos_supervisores(caminho: str, sup) -> bool:
    if not sup or not sup.linhas or not sup.data_mensagem:
        return False
    try:
        placas = set(ler_exportacao_ss(caminho)["placa"])
    except Exception:
        return False
    return bool(placas) and len(placas & set(sup.nomes)) * 2 >= len(placas)


def _edicoes_ja_salvas(res, tipo: str) -> dict:
    """Correções já gravadas no Histórico para o mesmo dia (das placas que continuam na mensagem)."""
    from banco import obter_historico
    if not res or not res.data_mensagem:
        return {}
    salvo = obter_historico(res.data_mensagem.isoformat(), tipo)
    return {p: t for p, t in (salvo or {}).get("edicoes", {}).items() if p in res.linhas}


def salvar_historico_atual(resultado) -> None:
    """Guarda a mensagem do dia (com as edições da sessão) no histórico."""
    usuario = usuario_atual()
    salvar_historico(resultado.data_mensagem, session.get("uploaded_file_name", ""), resultado.linhas,
                     session.get("mensagem_edicoes", {}), usuario["nome"] if usuario else "",
                     originais=getattr(resultado, "originais", None), lugares=getattr(resultado, "lugares", None))


def resultado_supervisores(caminho: str | None):
    """Mensagem dos supervisores (planilha da SS + vínculos), ou None."""
    if not caminho:
        return None
    vinculos = nomes_por_placa()
    if not vinculos:
        return None
    try:
        return aplicar_regras_mensagem(montar_mensagem_supervisores(ler_exportacao_ss(caminho), vinculos, unidades.locais_atuais()[0],
                                            residencias_conhecidas(), hoteis_conhecidos()))
    except FormatoSSDesconhecido:
        return None
    except Exception as exc:
        registro.erro("Mensagem dos supervisores: falha ao montar", exc)
        return None


def texto_supervisores(res) -> str:
    return montar_texto_supervisores(res.data_mensagem, res.linhas, res.nomes, session.get("supervisores_edicoes", {}))


def salvar_historico_supervisores(res) -> None:
    usuario = usuario_atual()
    salvar_historico(res.data_mensagem, session.get("uploaded_file_name", ""), res.linhas, session.get("supervisores_edicoes", {}),
                     usuario["nome"] if usuario else "", tipo="supervisores", nomes=res.nomes,
                     originais=getattr(res, "originais", None), lugares=getattr(res, "lugares", None))


def texto_mensagem(resultado) -> str:
    return montar_texto(resultado.data_mensagem, resultado.linhas, session.get("mensagem_edicoes", {}))


def _pois_ajustados(raio: float) -> list[dict]:
    ajustados = []
    for p in get_saved_pois():
        copia = {k: v for k, v in p.items() if k != "id"}
        try:
            raio_orig = float(str(copia.get("raio_metros")).replace(",", ".")) if copia.get("raio_metros") is not None else 200.0
        except (ValueError, TypeError):
            raio_orig = 200.0
        copia["raio_metros"] = max(raio_orig, raio)
        ajustados.append(copia)
    return ajustados


def _painel_json(p: dict) -> dict:
    """Dados do gráfico interativo (só tipos simples, para ir no HTML)."""
    return {
        "serie": p["serie"],
        "eventos": [{"tipo": e["tipo"], "t": e["hora"].strftime("%Y-%m-%dT%H:%M:%S"), "hora": e["hora"].strftime("%d/%m %H:%M"),
                     "v": e["velocidade"], "local": e["local"], "link": e["link"], "duracao_s": e["duracao_s"]} for e in p["eventos"]],
        "pico": {"t": p["pico"]["hora"].strftime("%Y-%m-%dT%H:%M:%S"), "v": p["pico"]["velocidade"]},
    }


def _data_extenso(d) -> str:
    return f"{d.day} de {_MESES[d.month - 1]} de {d.year}"


@bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    if request.method == "POST":
        arquivo_pois = request.files.get("arquivo_pois")
        if request.form.get("action") == "import_pois" or (arquivo_pois and arquivo_pois.filename):
            from rotas.comum import tem_permissao
            if not tem_permissao(usuario_atual(), "cadastros"):
                flash("Você não tem permissão para importar POIs (Editar cadastros).", "warning")
                return redirect(url_for("analise.index"))
            if not arquivo_pois or not arquivo_pois.filename:
                flash("Selecione um arquivo CSV ou Excel de POIs para importar.", "warning")
            else:
                try:
                    importados = parse_poi_dataframe(carregar_arquivo(arquivo_pois))
                    save_saved_pois(importados)
                    flash(f"{len(importados)} POI(s) importado(s) com sucesso.", "success")
                except Exception as erro:
                    flash(f"Erro ao processar POIs: {erro}", "danger")
            return redirect(url_for("configuracoes.pois"))

        arquivo = request.files.get("arquivo")
        if not arquivo or not arquivo.filename:
            flash("Selecione a planilha de rastreamento (CSV ou Excel).", "warning")
            return redirect(url_for("analise.index"))
        try:
            novo = salvar_upload(arquivo)
        except Exception as erro:
            flash(str(erro), "danger")
            return redirect(url_for("analise.index"))
        cleanup_cached_file()
        session["uploaded_file_path"] = novo
        session["uploaded_file_name"] = arquivo.filename
        session["mensagem_edicoes"] = {}
        session["supervisores_edicoes"] = {}
        session["mensagem_sugestoes"] = {}
        resultado = resultado_mensagem(novo)
        sup = resultado_supervisores(novo)
        # Cada planilha é de UMA mensagem: a dos supervisores (maioria das placas vinculadas) ou a das
        # carretas. Só o Histórico dela é gravado; antes, uma sobrescrevia o Histórico da outra.
        tipo = "supervisores" if _eh_planilha_dos_supervisores(novo, sup) else "carretas"
        session["tipo_planilha"] = tipo
        if tipo == "supervisores":
            session["supervisores_edicoes"] = _edicoes_ja_salvas(sup, "supervisores")
            salvar_historico_supervisores(sup)
        elif resultado and resultado.data_mensagem:
            # reenviar a planilha do mesmo dia mantém as correções já feitas (antes elas eram apagadas)
            session["mensagem_edicoes"] = _edicoes_ja_salvas(resultado, "carretas")
            salvar_historico_atual(resultado)
        try:  # aprende onde fica a residência de cada placa (POI "Residência ...") e os lugares habituais
            df_novo = ler_exportacao_ss(novo)
            salvar_residencias(residencias_da_planilha(df_novo))
            from mensagem_saidas.habitos import visitas_da_planilha
            registrar_habitos(visitas_da_planilha(df_novo, unidades.locais_atuais()[0]), df_novo["data_hora"].max().date())
            from dashboard import metricas_por_dia
            from banco import salvar_metricas_dia
            for dia, linhas in metricas_por_dia(df_novo, unidades.locais_atuais()[0], tipo).items():
                salvar_metricas_dia(dia, linhas)
        except Exception as erro:
            if not isinstance(erro, FormatoSSDesconhecido):
                registro.erro("Aprendizado da planilha (residências/hábitos)", erro)
        aba = "supervisores" if tipo == "supervisores" else ("mensagem" if resultado else "relatorio")
        return redirect(f"/?aba={aba}")

    caminho = arquivo_atual()
    contexto = {"arquivo_nome": session.get("uploaded_file_name", ""), "tem_arquivo": bool(caminho), "docx_available": DOCX_DISPONIVEL}
    if not caminho:
        return render_template("analise.html", **contexto, aba=None, resultado=None, placas=[])

    resultado = resultado_mensagem(caminho)
    erro_locais = unidades.locais_atuais()[1]
    if erro_locais:
        flash(erro_locais, "warning")
    aba = request.args.get("aba") or ("mensagem" if resultado else "relatorio")
    if aba == "resumo":  # endereço antigo
        aba = "supervisores"
    if aba == "paradas":  # Paradas sem POI virou o Mapa do dia (com a lista ao lado)
        aba = "mapa"
    if aba not in ABAS or (aba in ("mensagem", "painel") and not resultado):
        aba = "relatorio"
    try:
        raio = float(request.args.get("raio", 200) or 200)
    except ValueError:
        raio = 200.0

    try:
        df_full = carregar_arquivo(caminho)
        placa_col = resolver_coluna(df_full, ["Placa", "placa", "plate"])
        placas = sorted(df_full[placa_col].dropna().astype(str).unique().tolist())
    except Exception as erro:
        flash(f"Não foi possível ler a planilha: {erro}", "danger")
        cleanup_cached_file()
        return redirect(url_for("analise.index"))

    placa_pedida = request.args.get("placa", "")
    placa = placa_pedida or (placas[0] if placas else "")
    contexto.update(aba=aba, resultado=resultado, placas=placas, placa_escolhida=placa, raio=raio)
    if resultado and resultado.data_mensagem:
        contexto["data_extenso"] = _data_extenso(resultado.data_mensagem)

    try:
        if aba == "mensagem":
            edicoes = session.get("mensagem_edicoes", {})
            contexto.update(edicoes=edicoes, texto_completo=texto_mensagem(resultado),
                            posicoes=obter_posicoes_placas(df_full))
        elif aba == "painel":
            df_ss = ler_exportacao_ss(caminho)
            if placa_pedida and placa_pedida in set(df_ss["placa"]):
                contexto["painel"] = painel_placa(df_ss, placa_pedida)
                contexto["painel_json"] = _painel_json(contexto["painel"])
                try:
                    from mensagem_saidas.habitos import paradas_com_motivo
                    regs_placa = df_ss[df_ss["placa"] == placa_pedida].sort_values("data_hora")
                    contexto["paradas_placa"] = paradas_com_motivo(regs_placa, unidades.locais_atuais()[0],
                                                                   habitos_da_placa(placa_pedida), df_ss["data_hora"].max().date())
                except Exception as exc:
                    registro.erro("Painel: paradas com motivo", exc)
            else:
                contexto["frota"] = painel_frota(df_ss)
        elif aba == "supervisores" and resultado and resultado_supervisores(caminho):
            sup = resultado_supervisores(caminho)
            contexto.update(sup=sup, sup_edicoes=session.get("supervisores_edicoes", {}), sup_texto=texto_supervisores(sup),
                            posicoes=obter_posicoes_placas(df_full))
        elif aba == "supervisores":
            # Relatório dos supervisores (antigo Resumo geral): nomes vêm do vínculo supervisor ↔ veículo.
            regras = regras_do_relatorio()
            refinar = (lambda texto: agente_ia.refinar_relatorio(texto, regras)) if agente_ia else None
            resumo = gerar_resumo_geral_placas(df_full, _pois_ajustados(raio), raio_tolerancia_m=raio, refinar=refinar,
                                               nomes_por_placa=nomes_por_placa())
            session["word_summary"] = resumo
            contexto.update(resumo_linhas=[l for l in resumo.split("\n\n") if l.strip()], posicoes=obter_posicoes_placas(df_full))
        elif aba == "relatorio" and placa:
            df_placa = df_full[df_full[placa_col].astype(str) == placa]
            bruto = RastreamentoAnalyzer(pois=_pois_ajustados(raio), raio_tolerancia_m=raio).gerar_relatorio(df_placa)
            contexto["relatorio"] = agente_ia.refinar_relatorio(bruto, regras_do_relatorio()) if agente_ia else bruto
        elif aba == "linha" and placa:
            contexto["eventos"] = gerar_timeline_viagem(df_full, placa, _pois_ajustados(raio), _limite_da_placa(caminho, placa), raio)
        elif aba == "mapa":
            mapa = None
            try:
                from mensagem_saidas.mapa import dados_mapa, tem_coordenadas
                df_ss = ler_exportacao_ss(caminho)
                if tem_coordenadas(df_ss):
                    hoje = df_ss["data_hora"].max().date()
                    mapa = dados_mapa(df_ss, unidades.locais_atuais()[0],
                                      {p: habitos_da_placa(p) for p in df_ss["placa"].unique()}, hoje)
            except FormatoSSDesconhecido:
                mapa = None
            contexto["mapa"] = mapa
            if mapa is None:   # planilha sem coordenadas (ou de outro fornecedor): lista antiga
                contexto["paradas"] = find_suspicious_stops(df_full, raio, None, _pois_ajustados(raio))
    except Exception as erro:
        flash(f"Erro ao gerar a análise: {erro}", "danger")

    return render_template("analise.html", **contexto)


@bp.route("/download_word")
@login_required
def download_word():
    resultado = resultado_mensagem(arquivo_atual())
    sup = resultado_supervisores(arquivo_atual()) if request.args.get("tipo") == "supervisores" else None
    if sup is not None and sup.data_mensagem:
        texto, nome = texto_supervisores(sup), f"saida_supervisores_{sup.data_mensagem:%d-%m-%Y}.docx"
    elif request.args.get("tipo") != "supervisores" and resultado is not None and resultado.data_mensagem:
        texto, nome = texto_mensagem(resultado), f"mensagem_saidas_{resultado.data_mensagem:%d-%m-%Y}.docx"
    elif session.get("word_summary") and arquivo_atual():
        texto, nome = session["word_summary"], "resumo_geral_frotas.docx"
    else:
        flash("Envie a planilha e abra a Mensagem do dia (ou o Resumo geral) para gerar o Word.", "warning")
        return redirect("/")
    try:
        doc_bytes = gerar_word_bytes(texto)
    except RuntimeError as error:
        flash(str(error), "danger")
        return redirect("/")
    return send_file(
        BytesIO(doc_bytes),
        as_attachment=True,
        download_name=nome,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@bp.route("/upload_rastreamento", methods=["POST"])
@login_required
def upload_rastreamento():
    """
    Rota para upload de arquivos de rastreamento de qualquer fonte.
    Compatível com SS Telemática, Vivo, TIM, etc.
    """
    arquivo = request.files.get("arquivo")
    nome_fonte = request.form.get("nome_fonte", "GENERICA")

    if not arquivo or not arquivo.filename:
        flash("Selecione um arquivo", "warning")
        return redirect("/")

    caminho_temp: str | None = None
    try:
        caminho_temp = salvar_upload(arquivo)
        eventos, stats = ler_rastreamento(caminho_temp, nome_fonte)
        df = AdaptadorParaRastreamento.eventos_para_dataframe(eventos)

        # O DataFrame vai para um CSV temporário no servidor; a sessão (que é
        # um cookie limitado a ~4 KB) guarda apenas o caminho. Assim o arquivo
        # convertido segue o mesmo fluxo de análise de um upload comum.
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
        tmp.close()
        df.to_csv(tmp.name, index=False)
        cleanup_cached_file()
        session["uploaded_file_path"] = tmp.name
        session["uploaded_file_name"] = f"{arquivo.filename} ({nome_fonte})"
        session["stats_rastreamento"] = {
            k: v for k, v in stats.items() if isinstance(v, (int, float, str, bool))
        }

        flash(f"✅ {stats.get('eventos_validos', len(df))} eventos válidos de {nome_fonte}", "success")
    except Exception as e:
        flash(f"❌ Erro: {str(e)}", "danger")
    finally:
        if caminho_temp and os.path.exists(caminho_temp):
            os.unlink(caminho_temp)

    return redirect("/")


def _painel_da_requisicao():
    """(painel, registros) da placa pedida no JSON, ou (None, resposta de erro)."""
    dados = request.get_json(silent=True) or {}
    caminho = arquivo_atual()
    if not caminho:
        return None, (jsonify({"erro": "Envie a planilha da SS antes."}), 409)
    df = ler_exportacao_ss(caminho)
    placa = str(dados.get("placa", "")).strip()
    if placa not in set(df["placa"]):
        return None, (jsonify({"erro": "Placa não encontrada na planilha."}), 400)
    return (painel_placa(df, placa), df[df["placa"] == placa].sort_values("data_hora"), dados), None


@bp.route("/painel/perguntar", methods=["POST"])
@login_required
def painel_perguntar():
    pergunta = str((request.get_json(silent=True) or {}).get("pergunta", "")).strip()
    if not pergunta or len(pergunta) > 500:
        return jsonify({"erro": "Escreva uma pergunta de até 500 caracteres."}), 400
    ok, erro = _painel_da_requisicao()
    if erro:
        return erro
    painel, regs, _ = ok
    return jsonify(perguntas.responder(pergunta, painel, regs))
