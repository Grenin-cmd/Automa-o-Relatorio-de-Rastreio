"""Histórico da Mensagem do dia: mensagens de dias anteriores e o que foi editado."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, url_for

from banco import listar_historico, obter_historico
from flask import request

from mensagem_saidas.regras import montar_texto
from mensagem_saidas.supervisores import montar_texto_supervisores
from rotas.comum import exige_permissao, login_required

bp = Blueprint("historico", __name__)


def _aprendizado():
    from banco import sugestoes_ignoradas
    from mensagem_saidas.aprendizado import analisar
    historicos = [(t, r) for t in ("carretas", "supervisores") for r in listar_historico(t)]
    return analisar(historicos, sugestoes_ignoradas())


@bp.route("/historico")
@login_required
def lista():
    tipo = "supervisores" if request.args.get("tipo") == "supervisores" else "carretas"
    from banco import regras_da_mensagem
    from mensagem_saidas.habitos import link_celula
    return render_template("historico.html", dias=listar_historico(tipo), tipo=tipo, aprendizado=_aprendizado(),
                           regras_fixas=regras_da_mensagem(), link_celula=link_celula)


@bp.route("/historico/aprendizado", methods=["POST"])
@exige_permissao("cadastros")
def aprendizado():
    from banco import CATEGORIA_MENSAGEM, adicionar_regra, ignorar_sugestao
    chave = request.form.get("chave", "")
    sugestao = next((s for s in _aprendizado().sugestoes if s.chave == chave), None)
    if sugestao is None:
        flash("Essa sugestão não está mais disponível.", "warning")
    elif request.form.get("acao") == "aceitar":
        adicionar_regra(sugestao.regra, CATEGORIA_MENSAGEM)
        ignorar_sugestao(chave)
        flash(f"Fixada como regra: {sugestao.regra}.", "success")
    else:
        ignorar_sugestao(chave)
        flash("Correção desativada: ela não será mais aplicada.", "success")
    return redirect(url_for("historico.lista"))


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
