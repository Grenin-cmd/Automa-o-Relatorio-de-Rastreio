"""Histórico da Mensagem do dia: mensagens de dias anteriores e o que foi editado."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, url_for

from banco import listar_historico, obter_historico
from mensagem_saidas.regras import montar_texto
from rotas.comum import login_required

bp = Blueprint("historico", __name__)


@bp.route("/historico")
@login_required
def lista():
    return render_template("historico.html", dias=listar_historico())


@bp.route("/historico/<data_iso>")
@login_required
def dia(data_iso: str):
    registro = obter_historico(data_iso)
    if registro is None:
        flash("Não há mensagem salva para essa data.", "warning")
        return redirect(url_for("historico.lista"))
    edicoes = {p: t for p, t in registro["edicoes"].items() if p in registro["linhas"]}
    return render_template(
        "historico_dia.html",
        registro=registro,
        texto_final=montar_texto(registro["data"], registro["linhas"], edicoes),
        editadas=[(p, registro["linhas"][p], t) for p, t in edicoes.items()],
    )
