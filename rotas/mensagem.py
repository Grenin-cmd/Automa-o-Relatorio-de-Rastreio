"""Mensagem do dia (aba da Análise de rastreio): edição por placa e Excel do aprendiz."""
from __future__ import annotations

from io import BytesIO

from flask import Blueprint, flash, redirect, request, send_file, session

from mensagem_saidas.relatorio import chave_sugestao, gerar_excel_pontos
from banco import salvar_hotel
from mensagem_saidas.sugestao import sugerir_nome
from mensagem_saidas.supervisores import extrair_hotel
from rotas.analise import arquivo_atual, resultado_mensagem, resultado_supervisores, salvar_historico_atual, salvar_historico_supervisores
from rotas.comum import login_required

bp = Blueprint("mensagem", __name__)

_MAX_SUGESTOES = 10


@bp.route("/mensagem_saidas")
def mensagem_saidas():
    return redirect("/?aba=mensagem")


@bp.route("/mensagem/editar", methods=["POST"])
@login_required
def editar():
    placa = request.form.get("placa", "").strip()
    supervisores = request.form.get("tipo") == "supervisores"
    chave = "supervisores_edicoes" if supervisores else "mensagem_edicoes"
    edicoes = dict(session.get(chave, {}))
    if placa:
        if request.form.get("acao") == "restaurar":
            edicoes.pop(placa, None)
            flash(f"{placa}: texto original restaurado.", "success")
        else:
            texto = " ".join(request.form.get("texto", "").split())
            if texto:
                edicoes[placa] = texto
                flash(f"{placa}: linha atualizada.", "success")
                hotel = extrair_hotel(texto) if supervisores else None
                if hotel:
                    salvar_hotel(placa, hotel[1], hotel[0])
    session[chave] = edicoes
    if supervisores:
        sup = resultado_supervisores(arquivo_atual())
        if sup and sup.data_mensagem and session.get("tipo_planilha") == "supervisores":
            salvar_historico_supervisores(sup)
        return redirect(f"/?aba=supervisores#sup-{placa}")
    resultado = resultado_mensagem(arquivo_atual())
    if resultado and resultado.data_mensagem and session.get("tipo_planilha", "carretas") == "carretas":
        salvar_historico_atual(resultado)   # planilha dos supervisores não grava Histórico de carretas
    return redirect(f"/?aba=mensagem#placa-{placa}")


@bp.route("/mensagem/excel")
@login_required
def excel():
    resultado = resultado_mensagem(arquivo_atual())
    if resultado is None or not resultado.data_mensagem:
        flash("Envie a planilha da SS primeiro.", "warning")
        return redirect("/")
    cache = dict(session.get("mensagem_sugestoes", {}))
    pendentes = [p for p in resultado.pontos_sem_poi if p.lat is not None and chave_sugestao(p.lat, p.lon) not in cache]
    for p in pendentes[:_MAX_SUGESTOES]:
        cache[chave_sugestao(p.lat, p.lon)] = sugerir_nome(p.lat, p.lon, timeout_s=3.0) or ""
    session["mensagem_sugestoes"] = cache
    dados = gerar_excel_pontos(resultado.pontos_sem_poi, cache)
    return send_file(BytesIO(dados), as_attachment=True,
                     download_name=f"pontos_para_cadastrar_na_ss_{resultado.data_mensagem:%d-%m-%Y}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
