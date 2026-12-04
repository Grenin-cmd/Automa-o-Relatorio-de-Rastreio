"""Cadastros: Base de POIs, Regras de texto e Usuários."""
from __future__ import annotations

import sqlite3
import uuid

from flask import Blueprint, flash, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

import seguranca

bp = Blueprint("configuracoes", __name__)
from banco import adicionar_regra, get_connection, get_saved_pois, invalidar_cache_pois, invalidar_cache_regras
from rotas.comum import exige_permissao, login_required, usuario_atual


@bp.route("/pois")
@exige_permissao("cadastros")
def pois():
    return render_template("pois.html", total_pois=len(get_saved_pois()))


@bp.route("/locais.csv")
@exige_permissao("cadastros")
def baixar_locais():
    import os
    from flask import send_file
    import config
    from mensagem_saidas import unidades
    unidades.locais_atuais()  # cria o arquivo padrão se ainda não existir
    return send_file(os.path.join(config.data_dir(), unidades.ARQUIVO_LOCAIS), as_attachment=True,
                     download_name="locais.csv", mimetype="text/csv")


@bp.route("/locais", methods=["POST"])
@exige_permissao("cadastros")
def enviar_locais():
    import os
    import config
    from mensagem_saidas import unidades
    arquivo = request.files.get("arquivo_locais")
    if not arquivo or not arquivo.filename:
        flash("Selecione o arquivo locais.csv.", "warning")
        return redirect(url_for("configuracoes.pois"))
    try:
        texto = unidades._decodificar(arquivo.read())
        locais = unidades.ler_locais_csv(texto)
    except ValueError as erro:
        flash(f"Nenhuma alteração feita. {erro}", "danger")
        return redirect(url_for("configuracoes.pois"))
    with open(os.path.join(config.data_dir(), unidades.ARQUIVO_LOCAIS), "w", encoding="cp1252", errors="replace", newline="") as fh:
        fh.write(unidades.escrever_locais_csv(locais))
    flash(f"Lista de locais da mensagem atualizada ({len(locais)} locais).", "success")
    return redirect(url_for("configuracoes.pois"))


@bp.route("/supervisores", methods=["GET", "POST"])
@exige_permissao("cadastros")
def supervisores():
    import banco
    if request.method == "POST":
        acao = request.form.get("acao")
        try:
            if acao == "novo_supervisor":
                banco.salvar_supervisor(request.form.get("nome", ""))
                flash("Supervisor cadastrado.", "success")
            elif acao == "renomear":
                banco.salvar_supervisor(request.form.get("nome", ""), request.form.get("supervisor_id"))
                flash("Nome atualizado.", "success")
            elif acao == "excluir_supervisor":
                banco.excluir_supervisor(request.form.get("supervisor_id", ""))
                flash("Supervisor excluído; os veículos dele ficaram sem supervisor.", "success")
            elif acao == "vincular":
                placa = request.form.get("placa", "")
                banco.vincular_placa(placa, request.form.get("supervisor_id", ""))
                flash(f"{placa.upper()} vinculada.", "success")
            elif acao == "importar_mensagem":
                novos, total = banco.importar_vinculos_de_mensagem(request.form.get("mensagem", ""))
                flash(f"{total} placa(s) vinculada(s); {novos} supervisor(es) novo(s).", "success")
            elif acao == "desvincular":
                banco.desvincular_placa(request.form.get("placa", ""))
                flash("Veículo desvinculado.", "success")
        except ValueError as erro:
            flash(str(erro), "danger")
        return redirect(url_for("configuracoes.supervisores"))

    lista = banco.listar_supervisores()
    vinculadas = {p for s in lista for p in s["placas"]}
    placas_planilha = []
    from rotas.analise import arquivo_atual
    caminho = arquivo_atual()
    if caminho:
        try:
            from arquivos import carregar_arquivo
            from utils import resolver_coluna
            df = carregar_arquivo(caminho)
            col = resolver_coluna(df, ["Placa", "placa", "plate"])
            placas_planilha = sorted({" ".join(str(p).split()).upper() for p in df[col].dropna()})
        except Exception:
            placas_planilha = []
    return render_template("supervisores.html", supervisores=lista, total_vinculos=len(vinculadas),
                           placas_planilha=placas_planilha, sem_supervisor=[p for p in placas_planilha if p not in vinculadas])


@bp.route("/regras")
@exige_permissao("cadastros")
def regras():
    return render_template("regras.html")


@bp.route("/configuracoes", methods=["GET", "POST"])
@login_required
def configuracoes():
    """Endereço antigo: GET vai para a Base de POIs; POST (formulários antigos) segue para Usuários."""
    if request.method == "GET":
        return redirect(url_for("configuracoes.pois"))
    return usuarios()


@bp.route("/usuarios", methods=["GET", "POST"])
@exige_permissao("usuarios")
def usuarios():
    usuario = usuario_atual()
    if request.method == "POST":

        acao = request.form.get("acao")
        if acao == "criar_usuario":
            nome = request.form.get("nome", "").strip()
            senha = request.form.get("senha", "")
            pode_cadastrar = 1 if request.form.get("pode_cadastrar_usuarios") == "1" else 0
            pode_cadastros = 1 if request.form.get("pode_editar_cadastros") == "1" else 0
            pode_configurar = 1 if request.form.get("pode_configurar") == "1" else 0
            erro_senha = seguranca.validar_nova_senha(senha) if senha else None
            if not nome or not senha:
                flash("Informe nome e senha para cadastrar o usuário.", "warning")
            elif erro_senha:
                flash(erro_senha, "warning")
            else:
                conn = get_connection()
                try:
                    # Senha definida pelo administrador é provisória: o usuário
                    # escolhe a própria no primeiro acesso.
                    conn.execute(
                        "INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios, pode_editar_cadastros, pode_configurar,"
                        " deve_trocar_senha) VALUES (?, ?, ?, ?, ?, ?, 1)",
                        (uuid.uuid4().hex, nome, generate_password_hash(senha), pode_cadastrar, pode_cadastros, pode_configurar),
                    )
                    conn.commit()
                    flash(f"Usuário {nome} cadastrado com sucesso.", "success")
                except sqlite3.IntegrityError:
                    flash("Já existe um usuário com esse nome.", "warning")
                finally:
                    conn.close()
        elif acao == "salvar_permissoes":
            usuario_id = request.form.get("usuario_id", "")
            valores = {c: 1 if request.form.get(c) == "1" else 0
                       for c in ("pode_cadastrar_usuarios", "pode_editar_cadastros", "pode_configurar")}
            if usuario_id == usuario["id"] and not valores["pode_cadastrar_usuarios"]:
                flash("Você não pode tirar de si mesmo a função de gerenciar usuários.", "warning")
            else:
                conn = get_connection()
                try:
                    conn.execute("UPDATE usuarios SET pode_cadastrar_usuarios = ?, pode_editar_cadastros = ?, pode_configurar = ? WHERE id = ?",
                                 (valores["pode_cadastrar_usuarios"], valores["pode_editar_cadastros"], valores["pode_configurar"], usuario_id))
                    conn.commit()
                    flash("Permissões atualizadas.", "success")
                finally:
                    conn.close()
        elif acao == "excluir_usuario":
            usuario_id = request.form.get("usuario_id", "")
            if usuario_id == usuario["id"]:
                flash("Você não pode excluir o seu próprio usuário.", "warning")
            else:
                conn = get_connection()
                try:
                    alvo = conn.execute("SELECT nome FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
                    if alvo is None:
                        flash("Usuário não encontrado.", "warning")
                    else:
                        conn.execute("DELETE FROM usuarios WHERE id = ?", (usuario_id,))
                        conn.commit()
                        flash(f"Usuário {alvo['nome']} excluído.", "success")
                finally:
                    conn.close()
        elif acao == "alternar_ativo":
            usuario_id = request.form.get("usuario_id", "")
            if usuario_id == usuario["id"]:
                flash("Você não pode desativar o seu próprio perfil.", "warning")
            else:
                conn = get_connection()
                try:
                    conn.execute(
                        "UPDATE usuarios SET ativo = CASE ativo WHEN 1 THEN 0 ELSE 1 END WHERE id = ?",
                        (usuario_id,),
                    )
                    conn.commit()
                    flash("Situação do usuário atualizada.", "success")
                finally:
                    conn.close()
        elif acao == "redefinir_senha":
            usuario_id = request.form.get("usuario_id", "")
            if usuario_id == usuario["id"]:
                flash("Use a opção 'Trocar minha senha' para alterar a sua.", "warning")
            else:
                senha_temporaria = seguranca.gerar_senha_temporaria()
                conn = get_connection()
                try:
                    cursor = conn.execute(
                        "UPDATE usuarios SET senha_hash = ?, deve_trocar_senha = 1 WHERE id = ?",
                        (generate_password_hash(senha_temporaria), usuario_id),
                    )
                    conn.commit()
                    if cursor.rowcount:
                        flash(
                            f"Senha temporária: {senha_temporaria} — repasse ao usuário; "
                            "ele deverá trocá-la no próximo acesso.",
                            "success",
                        )
                    else:
                        flash("Usuário não encontrado.", "warning")
                finally:
                    conn.close()
        return redirect(url_for("configuracoes.usuarios"))

    conn = get_connection()
    try:
        lista = [dict(row) for row in conn.execute(
            "SELECT id, nome, pode_cadastrar_usuarios, pode_editar_cadastros, pode_configurar, ativo FROM usuarios ORDER BY nome COLLATE NOCASE"
        ).fetchall()]
    finally:
        conn.close()
    return render_template("usuarios.html", usuarios=lista)


@bp.route("/excluir_regras", methods=["POST"])
@exige_permissao("cadastros")
def excluir_regras():
    regra_ids = request.form.getlist("regra_ids")
    voltar = "/historico" if request.form.get("voltar") == "/historico" else url_for("configuracoes.regras")
    if not regra_ids:
        flash("Nenhuma regra selecionada para exclusão.", "warning")
        return redirect(voltar)

    conn = get_connection()
    try:
        placeholders = ",".join("?" for _ in regra_ids)
        conn.execute(f"DELETE FROM regras_refinamento WHERE id IN ({placeholders})", tuple(regra_ids))
        conn.commit()
        flash(f"{len(regra_ids)} regra(s) excluída(s) com sucesso!", "success")
    except Exception as e:
        flash(f"Erro ao excluir regras: {e}", "danger")
    finally:
        conn.close()
        invalidar_cache_regras()
    return redirect(voltar)


@bp.route("/excluir_pois", methods=["POST"])
@exige_permissao("cadastros")
def excluir_pois():
    poi_ids = request.form.getlist("poi_ids")
    if not poi_ids:
        flash("Nenhum POI selecionado para exclusão.", "warning")
        return redirect(url_for("configuracoes.pois"))

    conn = get_connection()
    try:
        placeholders = ",".join("?" for _ in poi_ids)
        conn.execute(f"DELETE FROM pois WHERE id IN ({placeholders})", tuple(poi_ids))
        conn.commit()
        flash(f"{len(poi_ids)} POI(s) excluído(s) com sucesso!", "success")
    except Exception as e:
        flash(f"Erro ao excluir POIs: {e}", "danger")
    finally:
        conn.close()
        invalidar_cache_pois()
    return redirect(url_for("configuracoes.pois"))


@bp.route("/adicionar_regra_feedback", methods=["POST"])
@exige_permissao("cadastros")
def adicionar_regra_feedback():
    descricao = request.form.get("descricao_regra", "").strip()
    categoria = request.form.get("categoria", "GERAL").strip()
    poi_id = request.form.get("poi_id") or None

    if not descricao:
        flash("A descrição da regra não pode estar vazia.", "warning")
    else:
        adicionar_regra(descricao, categoria, poi_id)
        flash("Regra salva.", "success")

    return redirect(url_for("configuracoes.regras"))


@bp.route("/sincronizacao", methods=["GET", "POST"])
@exige_permissao("configurar")
def sincronizacao():
    import sincronizacao as sinc
    if request.method == "POST":
        acao = request.form.get("acao")
        try:
            if acao == "salvar_pasta":
                sinc.definir_pasta(request.form.get("pasta", ""))
                if sinc.pasta_compartilhada():
                    r = sinc.sincronizar()
                    sinc.copiar_backup()
                    flash("Pasta salva e cadastros sincronizados." if r.get("ok") else f"Pasta salva, mas a sincronização falhou: {r.get('erro')}",
                          "success" if r.get("ok") else "warning")
                else:
                    flash("Sincronização desligada neste computador.", "success")
            elif acao == "sincronizar":
                r = sinc.sincronizar()
                flash("Cadastros sincronizados." if r.get("ok") else f"Não foi possível sincronizar: {r.get('erro')}",
                      "success" if r.get("ok") else "danger")
        except ValueError as erro:
            flash(str(erro), "danger")
        return redirect(url_for("configuracoes.sincronizacao"))
    return render_template("sincronizacao.html", sinc=sinc.estado(), comp=sinc.comparativo())


@bp.route("/erros.log")
@exige_permissao("configurar")
def baixar_erros():
    import registro
    from flask import Response
    texto = registro.ultimas_linhas(2000) or "Nenhum erro registrado.\n"
    return Response(texto, mimetype="text/plain; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=erros.log"})
