"""Dashboard: o que o sistema entregou hoje, quanto acerta e o que enxerga na frota."""
from __future__ import annotations

import os
from datetime import date, datetime

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

import banco
from arquivos import remover_temporario, salvar_upload
from config import data_dir
from dashboard import MINUTOS_POR_MENSAGEM, comparar_semanas, destaques_frota, graficos_relatorio, resumo_confiabilidade, resumo_relatorio, resumo_semana
from mensagem_saidas.leitura import FormatoSSDesconhecido, ler_exportacao_ss
from rotas.analise import arquivo_atual
from rotas.comum import login_required

bp = Blueprint("dashboard", __name__)
_DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def _info_sistema() -> dict:
    pasta = os.path.join(data_dir(), banco.PASTA_BACKUPS)
    backups = sorted(n for n in os.listdir(pasta) if n.endswith(".db")) if os.path.isdir(pasta) else []
    ultimo = datetime.fromtimestamp(os.path.getmtime(os.path.join(pasta, backups[-1]))) if backups else None
    conn = banco.get_connection()
    try:
        usuarios = conn.execute("SELECT COUNT(*) FROM usuarios WHERE ativo = 1").fetchone()[0]
    finally:
        conn.close()
    return {"ultimo_backup": ultimo, "backups": len(backups), "usuarios": usuarios,
            "vinculados": len(banco.nomes_por_placa()), "pois": len(banco.get_saved_pois())}


def _hoje(historico: list[dict]) -> dict | None:
    return historico[0] if historico else None


@bp.route("/dashboard", methods=["GET", "POST"])
@login_required
def painel():
    if request.method == "POST":
        if request.form.get("acao") == "usar_analise":
            remover_temporario(session.pop("dashboard_file_path", None))
            session.pop("dashboard_file_name", None)
        else:
            arquivo = request.files.get("arquivo_dashboard")
            if not arquivo or not arquivo.filename:
                flash("Selecione uma planilha da SS.", "warning")
            else:
                caminho = salvar_upload(arquivo)
                try:
                    ler_exportacao_ss(caminho)
                except Exception as erro:
                    remover_temporario(caminho)
                    flash(f"Planilha não reconhecida como exportação da SS: {erro}", "danger")
                    return redirect(url_for("dashboard.painel"))
                remover_temporario(session.get("dashboard_file_path"))
                session["dashboard_file_path"] = caminho
                session["dashboard_file_name"] = arquivo.filename
        return redirect(url_for("dashboard.painel"))

    hist_c, hist_s = banco.listar_historico("carretas"), banco.listar_historico("supervisores")
    proprio = session.get("dashboard_file_path")
    if proprio and not os.path.exists(proprio):
        proprio = None
    caminho = proprio or arquivo_atual()
    nome = session.get("dashboard_file_name") if proprio else session.get("uploaded_file_name")
    destaques = None
    if caminho:
        try:
            destaques = destaques_frota(ler_exportacao_ss(caminho))
        except (FormatoSSDesconhecido, ValueError, KeyError):
            destaques = None
    hoje = date.today()
    from datetime import timedelta
    from rotas.analise import correcoes_aprendidas
    semana = resumo_semana(banco.metricas_desde(hoje - timedelta(days=21)))
    return render_template(
        "dashboard.html", semana=semana, aprendidas=len(correcoes_aprendidas()), regras_fixas=len(banco.regras_da_mensagem()),
        data_extenso=f"{_DIAS[hoje.weekday()]}, {hoje.day} de {_MESES[hoje.month - 1]} de {hoje.year}",
        hoje=hoje, carretas=_hoje(hist_c), supervisores=_hoje(hist_s),
        confianca=resumo_confiabilidade(hist_c, hist_s), minutos_por_mensagem=MINUTOS_POR_MENSAGEM,
        destaques=destaques, planilha_nome=nome, planilha_propria=bool(proprio),
        mesma_da_analise=bool(caminho) and not proprio, sistema=_info_sistema(),
    )


@bp.route("/dashboard/semanal")
@login_required
def semanal():
    """Relatório da semana para o gestor (uma página para imprimir / salvar em PDF)."""
    from datetime import timedelta
    from rotas.analise import correcoes_aprendidas
    recentes = banco.metricas_desde(date.today() - timedelta(days=90))
    hoje = date.fromisoformat(recentes[-1]["data"]) if recentes else date.today()   # última semana COM dados
    inicio = hoje - timedelta(days=6)
    periodo_todo = [m for m in recentes if inicio.isoformat() <= m["data"] <= hoje.isoformat()]
    # placas escolhidas para o relatório (sem escolha = todas)
    todas = resumo_relatorio(periodo_todo, set(banco.nomes_por_placa()))
    escolhidas = {p for p in request.args.getlist("placa") if p}
    if not escolhidas or escolhidas >= {p["placa"] for p in todas["placas"]}:
        escolhidas = None
    periodo = [m for m in periodo_todo if escolhidas is None or m["placa"] in escolhidas]
    semana = resumo_semana(periodo)
    rel = todas if escolhidas is None else resumo_relatorio(periodo, set(banco.nomes_por_placa()))
    anterior = [m for m in banco.metricas_desde(inicio - timedelta(days=7))
                if m["data"] < inicio.isoformat() and (escolhidas is None or m["placa"] in escolhidas)]
    comparacao = comparar_semanas(rel["totais"], resumo_relatorio(anterior)["totais"]) if anterior else None
    hist = [r for t in ("carretas", "supervisores") for r in banco.listar_historico(t) if inicio <= r["data"] <= hoje]
    confianca = resumo_confiabilidade([r for r in hist if not r.get("nomes")], [r for r in hist if r.get("nomes")])
    dias_alta = {l["placa"]: sum(1 for c in l["celulas"] if c and c["nivel"] == "alta") for l in semana["placas"]}
    return render_template("relatorio_semanal.html", semana=semana, rel=rel, graficos=graficos_relatorio(periodo, rel),
                           confianca=confianca, dias_alta=dias_alta, todas=todas, escolhidas=escolhidas, comparacao=comparacao,
                           inicio=inicio, fim=hoje, gerado=datetime.now(), aprendidas=len(correcoes_aprendidas()),
                           minutos_por_mensagem=MINUTOS_POR_MENSAGEM)
