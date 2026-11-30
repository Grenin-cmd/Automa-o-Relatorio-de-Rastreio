import re
import uuid

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

import banco


@pytest.fixture
def pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(banco, "data_dir", lambda: str(tmp_path))
    monkeypatch.setenv("ADMIN_INICIAL_SENHA", "senha-do-admin-inicial")  # não gera arquivo de senha
    conn = banco.get_connection()
    conn.close()
    _init_sem_pedido(tmp_path)
    return tmp_path


def _init_sem_pedido(pasta):
    banco.init_db()


def _criar(nome):
    conn = banco.get_connection()
    conn.execute("INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios, deve_trocar_senha, ativo) VALUES (?, ?, ?, 1, 0, 0)",
                 (uuid.uuid4().hex, nome, generate_password_hash("senha-esquecida")))
    conn.commit()
    conn.close()


def _usuario(nome):
    conn = banco.get_connection()
    try:
        return conn.execute("SELECT * FROM usuarios WHERE nome = ? COLLATE NOCASE", (nome,)).fetchone()
    finally:
        conn.close()


@pytest.mark.parametrize("arquivo,conteudo", [
    ("redefinir_senha.txt", "{nome}\n"),
    ("redefinir_senha.txt.txt", "  {nome}  \r\n"),        # Windows escondendo a extensão
    ("redefinir_senha.txt", "﻿{nome}"),               # Bloco de Notas com BOM
])
def test_pedido_redefine_senha_e_obriga_troca(pasta, monkeypatch, arquivo, conteudo):
    nome = f"adm{uuid.uuid4().hex[:6]}"
    _criar(nome)
    (pasta / arquivo).write_text(conteudo.format(nome=nome.upper()), encoding="utf-8")
    banco.aplicar_pedido_de_redefinicao()
    assert not (pasta / arquivo).exists()
    texto = (pasta / banco.ARQUIVO_SENHA_INICIAL).read_text(encoding="utf-8")
    senha = re.search(r"Senha temporaria: (\S+)", texto).group(1)
    u = _usuario(nome)
    assert check_password_hash(u["senha_hash"], senha) and u["deve_trocar_senha"] == 1 and u["ativo"] == 1
    assert texto.startswith(f"Usuario: {u['nome']}")


def test_usuario_inexistente_nao_muda_nada(pasta):
    (pasta / "redefinir_senha.txt").write_text("ninguem_com_esse_nome", encoding="utf-8")
    banco.aplicar_pedido_de_redefinicao()
    assert not (pasta / "redefinir_senha.txt").exists()
    assert "não encontrado" in (pasta / "redefinir_senha_resultado.txt").read_text(encoding="utf-8")
    assert not (pasta / banco.ARQUIVO_SENHA_INICIAL).exists()


def test_sem_pedido_nao_faz_nada(pasta):
    banco.aplicar_pedido_de_redefinicao()
    assert [f.name for f in pasta.iterdir() if not f.name.startswith("poi_store.db") and f.name != "backups"] == []
