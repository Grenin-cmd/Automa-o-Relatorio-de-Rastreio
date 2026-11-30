"""Histórico da Mensagem do dia: mensagens de dias anteriores e o que foi editado."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, url_for

from banco import listar_historico, obter_historico
from flask import request

from mensagem_saidas.regras import montar_texto
from mensagem_saidas.supervisores import montar_texto_supervisores
from rotas.comum import login_required

bp = Blueprint("historico", __name__)


@bp.route("/historico")
@login_required
def lista():
    tipo = "supervisores" if request.args.get("tipo") == "supervisores" else "carretas"
    return render_template("historico.html", dias=listar_historico(tipo), tipo=tipo)


@bp.route("/historico/<data_iso>")
@login_required
def dia(data_iso: str):
    tipo = "supervisores" if request.args.get("tipo") == "supervisores" else "carretas"
    registro = obter_historico(data_iso, tipo)
    if registro is None:
        flash("Não há mensagem salva para essa data.", "warning")
        return redirect(url_for("historico.lista", **({"tipo": tipo} if tipo == "supervisores" else {})))
    edicoes = {p: t for p, t in registro["edicoes"].items() if p in registro["linhas"]}
    if tipo == "supervisores":
        texto_final = montar_texto_supervisores(registro["data"], registro["linhas"], registro["nomes"], edicoes)
    else:
        texto_final = montar_texto(registro["data"], registro["linhas"], edicoes)
    return render_template(
        "historico_dia.html",
        registro=registro, tipo=tipo,
        texto_final=texto_final,
        editadas=[(p, registro["linhas"][p], t) for p, t in edicoes.items()],
    )
