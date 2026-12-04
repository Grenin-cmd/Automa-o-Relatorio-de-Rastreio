"""Permissões por função e política de senha."""
import io
import uuid

from werkzeug.security import generate_password_hash

import app
import banco
from tests.helpers_web import cliente_logado, post, token


def _usuario(cadastros=0, configurar=0, usuarios=0, deve_trocar=0, senha="senhaforte1"):
    nome = f"p{uuid.uuid4().hex[:8]}"
    conn = banco.get_connection()
    conn.execute("INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios, pode_editar_cadastros, pode_configurar,"
                 " deve_trocar_senha) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (uuid.uuid4().hex, nome, generate_password_hash(senha), usuarios, cadastros, configurar, deve_trocar))
    conn.commit(); conn.close()
    c = app.app.test_client()
    c.post("/login", data={"nome": nome, "senha": senha, "csrf_token": token(c)})
    return c, nome


def test_usuario_padrao_nao_ve_nem_acessa_cadastros():
    c, _ = _usuario()
    menu = c.get("/").get_data(as_text=True)
    assert 'href="/pois"' not in menu and 'href="/supervisores"' not in menu and 'href="/sincronizacao"' not in menu
    for url in ("/pois", "/supervisores", "/sincronizacao", "/usuarios", "/erros.log", "/locais.csv"):
        r = c.get(url)
        assert r.status_code == 302 and r.headers["Location"].endswith("/"), url
    n_antes = len(banco.get_saved_pois())
    post(c, "/excluir_pois", pagina="/", poi_ids="qualquer")
    r = c.post("/", data={"csrf_token": token(c, "/"), "action": "import_pois",
                          "arquivo_pois": (io.BytesIO(b"Local;Latitude;Longitude\nX;-20;-44\n"), "p.csv")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "não tem permissão" in r.get_data(as_text=True) and len(banco.get_saved_pois()) == n_antes


def test_cada_funcao_libera_so_a_sua_parte():
    c, _ = _usuario(cadastros=1)
    assert c.get("/supervisores").status_code == 200 and c.get("/sincronizacao").status_code == 302
    c, _ = _usuario(configurar=1)
    assert c.get("/sincronizacao").status_code == 200 and c.get("/pois").status_code == 302


def test_senha_so_troca_no_primeiro_acesso_ou_quem_gerencia_usuarios():
    c, _ = _usuario()                                            # padrão, já trocou a provisória
    assert "Trocar senha" not in c.get("/perfil").get_data(as_text=True)
    r = post(c, "/trocar_senha", senha_atual="senhaforte1", nova_senha="outrasenha9", confirmacao="outrasenha9")
    assert r.status_code == 302 and r.headers["Location"].endswith("/perfil")
    c2 = app.app.test_client()                                    # a senha não mudou
    c, nome = _usuario(deve_trocar=1)                             # primeiro acesso: troca obrigatória continua
    assert c.get("/").headers["Location"].endswith("/trocar_senha")
    post(c, "/trocar_senha", pagina="/trocar_senha", senha_atual="senhaforte1", nova_senha="minhasenha9", confirmacao="minhasenha9")
    r = c2.post("/login", data={"nome": nome, "senha": "minhasenha9", "csrf_token": token(c2)})
    assert r.status_code == 302 and "/login" not in r.headers["Location"]
    c, _ = _usuario(usuarios=1)                                   # gerente de usuários troca a própria
    assert "Trocar senha" in c.get("/perfil").get_data(as_text=True)


def test_gerenciar_permissoes_e_excluir_usuario():
    admin = cliente_logado()
    _, nome = _usuario()
    conn = banco.get_connection(); uid = conn.execute("SELECT id FROM usuarios WHERE nome = ?", (nome,)).fetchone()["id"]; conn.close()
    post(admin, "/usuarios", pagina="/usuarios", acao="salvar_permissoes", usuario_id=uid, pode_editar_cadastros="1")
    conn = banco.get_connection(); row = conn.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone(); conn.close()
    assert row["pode_editar_cadastros"] == 1 and row["pode_configurar"] == 0 and row["pode_cadastrar_usuarios"] == 0
    post(admin, "/usuarios", pagina="/usuarios", acao="excluir_usuario", usuario_id=uid)
    conn = banco.get_connection(); assert conn.execute("SELECT 1 FROM usuarios WHERE id = ?", (uid,)).fetchone() is None; conn.close()


def test_tema_por_usuario():
    c, _ = _usuario()
    post(c, "/perfil/tema", tema="escuro")
    assert 'data-theme="escuro"' in c.get("/perfil").get_data(as_text=True)
