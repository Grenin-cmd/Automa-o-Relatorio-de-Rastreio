"""Sincronização dos cadastros por pasta compartilhada: dois "computadores" (duas pastas
de dados) e uma pasta do setor."""
import json
import os

import pytest

import banco
import config
import sincronizacao as sinc


@pytest.fixture
def setor(tmp_path, monkeypatch):
    compartilhada = tmp_path / "setor"
    compartilhada.mkdir()
    pcs = {}

    def usar(nome):
        pasta = tmp_path / nome
        pasta.mkdir(exist_ok=True)
        monkeypatch.setenv("RASTREIO_DATA_DIR", str(pasta))
        monkeypatch.setenv("ADMIN_INICIAL_SENHA", "senhaforte1")
        if nome not in pcs:
            banco.init_db()
            sinc.definir_pasta(str(compartilhada))
            pcs[nome] = pasta
        banco.invalidar_cache_pois()
        banco.invalidar_cache_regras()
        return pasta

    yield usar, compartilhada
    monkeypatch.delenv("PASTA_COMPARTILHADA", raising=False)


def _poi(conn, pid, nome):
    conn.execute("INSERT INTO pois (id, nome, tipo, latitude, longitude) VALUES (?, ?, 'POSTO', -20.1, -44.2)", (pid, nome))


def test_cadastros_de_um_computador_aparecem_no_outro(setor):
    usar, compartilhada = setor
    usar("pc_a")
    sid = banco.salvar_supervisor("Fulano A")
    banco.vincular_placa("AAA-1A11", sid)
    conn = banco.get_connection(); _poi(conn, "p1", "POSTO TESTE"); conn.commit(); conn.close()
    banco.salvar_hotel("AAA-1A11", "Pimenta", "Hotel Mirante")
    assert sinc.sincronizar()["ok"]
    assert (compartilhada / sinc.ARQUIVO_REMOTO).exists()

    usar("pc_b")
    r = sinc.sincronizar()
    assert r["ok"] and r["recebidos"]["novos"] >= 4
    assert banco.nomes_por_placa()["AAA-1A11"] == "Fulano A"
    assert any(p["nome"] == "POSTO TESTE" for p in banco.get_saved_pois())
    assert banco.hoteis_conhecidos()[("AAA-1A11", "PIMENTA")] == "Hotel Mirante"


def test_alteracoes_e_exclusoes_dos_dois_lados_se_juntam(setor):
    usar, _ = setor
    usar("pc_a")
    sid = banco.salvar_supervisor("Ciclano")
    banco.vincular_placa("BBB-2B22", sid)
    banco.vincular_placa("BBB-3B33", sid)
    sinc.sincronizar()
    usar("pc_b")
    sinc.sincronizar()
    banco.desvincular_placa("BBB-2B22")                 # B apaga um vínculo
    sinc.sincronizar()
    usar("pc_a")
    banco.salvar_supervisor("Beltrano")                  # A cadastra outro supervisor sem saber do B
    sinc.sincronizar()
    nomes = banco.nomes_por_placa()
    assert "BBB-2B22" not in nomes and nomes["BBB-3B33"] == "Ciclano"   # exclusão do B chegou no A
    usar("pc_b")
    sinc.sincronizar()
    assert any(s["nome"] == "Beltrano" for s in banco.listar_supervisores())   # inclusão do A chegou no B
    assert "BBB-2B22" not in banco.nomes_por_placa()                           # e a exclusão não voltou


def test_lista_de_locais_e_usuarios(setor):
    usar, compartilhada = setor
    pasta_a = usar("pc_a")
    (pasta_a / "locais.csv").write_text("Nome na SS;Nome na mensagem\nTESTE;Teste\n", encoding="utf-8-sig")
    sinc.sincronizar()
    pasta_b = usar("pc_b")
    sinc.sincronizar()
    assert "TESTE;Teste" in (pasta_b / "locais.csv").read_text(encoding="utf-8-sig")
    remoto = json.loads((compartilhada / sinc.ARQUIVO_REMOTO).read_text(encoding="utf-8"))
    assert remoto["dados"]["usuarios"] and "senhaforte1" not in json.dumps(remoto)    # só o hash, nunca a senha


def test_pasta_indisponivel_nao_derruba(setor, tmp_path, monkeypatch):
    usar, _ = setor
    usar("pc_a")
    monkeypatch.setenv("PASTA_COMPARTILHADA", str(tmp_path / "nao-existe"))
    r = sinc.sincronizar()
    assert r["ok"] is False and "indisponível" in r["erro"]
    with pytest.raises(ValueError):
        sinc.definir_pasta(str(tmp_path / "nao-existe"))


def test_trava_vencida_e_liberada(setor):
    usar, compartilhada = setor
    usar("pc_a")
    trava = compartilhada / sinc.ARQUIVO_TRAVA
    trava.write_text("outro")
    os.utime(trava, (1, 1))                               # travada há muito tempo: quem travou caiu
    assert sinc.sincronizar()["ok"] and not trava.exists()


def test_migracao_da_pasta_do_programa(tmp_path):
    programa, dados = tmp_path / "programa", tmp_path / "dados"
    programa.mkdir()
    (programa / "poi_store.db").write_bytes(b"banco")
    (programa / "locais.csv").write_text("x")
    (programa / "backups").mkdir()
    assert set(config.migrar_dados(str(programa), str(dados))) == {"poi_store.db", "locais.csv", "backups/"}
    (programa / "poi_store.db").write_bytes(b"outro")
    assert config.migrar_dados(str(programa), str(dados)) == []          # nunca sobrescreve o que já está lá
    assert (dados / "poi_store.db").read_bytes() == b"banco"


def test_migracao_substitui_banco_vazio_criado_antes(tmp_path):
    import sqlite3
    programa, dados = tmp_path / "programa", tmp_path / "dados"
    programa.mkdir(); dados.mkdir()
    cheio = sqlite3.connect(programa / "poi_store.db")
    cheio.execute("CREATE TABLE supervisores (id TEXT, nome TEXT)"); cheio.execute("INSERT INTO supervisores VALUES ('1', 'Fulano')")
    cheio.commit(); cheio.close()
    vazio = sqlite3.connect(dados / "poi_store.db")
    vazio.execute("CREATE TABLE supervisores (id TEXT, nome TEXT)"); vazio.commit(); vazio.close()
    (dados / "config_local.json").write_text('{"pasta_compartilhada": "x"}')
    assert "poi_store.db" in config.migrar_dados(str(programa), str(dados))
    assert config.conteudo_do_banco(str(dados / "poi_store.db")) == 1
    assert list(dados.glob("poi_store_vazio_*.db"))                         # o vazio foi guardado, não apagado
    assert "pasta_compartilhada" in (dados / "config_local.json").read_text()  # configuração deste PC mantida
    assert config.migrar_dados(str(programa), str(dados)) == []             # com conteúdo, nunca mais substitui


def _criar_usuario(nome, senha):
    import uuid
    from werkzeug.security import generate_password_hash
    conn = banco.get_connection()
    conn.execute("INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios, deve_trocar_senha) VALUES (?, ?, ?, 0, 0)",
                 (uuid.uuid4().hex, nome, generate_password_hash(senha)))
    conn.commit(); conn.close()


def _nomes_usuarios():
    conn = banco.get_connection()
    nomes = [r["nome"] for r in conn.execute("SELECT nome FROM usuarios").fetchall()]
    conn.close()
    return nomes


def test_usuario_criado_num_computador_entra_no_outro(setor):
    import app
    from tests.helpers_web import token
    usar, _ = setor
    usar("pc_a")
    _criar_usuario("Maria Teste", "senhaforte9")
    assert sinc.sincronizar()["ok"]
    usar("pc_b")                                   # B ainda não sincronizou depois disso
    assert "Maria Teste" not in _nomes_usuarios()
    c = app.app.test_client()
    r = c.post("/login", data={"nome": "Maria Teste", "senha": "senhaforte9", "csrf_token": token(c)})
    assert r.status_code == 302 and "/login" not in r.headers["Location"]   # o login buscou na pasta e entrou
    assert "Maria Teste" in _nomes_usuarios()


def test_admin_de_cada_computador_vira_um_so(setor):
    usar, _ = setor
    usar("pc_a")
    sinc.sincronizar()
    usar("pc_b")                                   # o B também criou o próprio "admin" ao abrir
    sinc.sincronizar()
    assert [n for n in _nomes_usuarios() if n.lower() == "admin"] == ["admin"]
    usar("pc_a")
    sinc.sincronizar()
    assert [n for n in _nomes_usuarios() if n.lower() == "admin"] == ["admin"]


def test_backup_copiado_para_a_pasta_do_setor(setor):
    from datetime import date
    usar, compartilhada = setor
    usar("pc_a")
    destino = sinc.copiar_backup(date(2026, 12, 4))
    assert destino and os.path.exists(destino)
    assert os.path.dirname(destino) == os.path.join(str(compartilhada), "backups", sinc.nome_computador())
    assert sinc.copiar_backup(date(2026, 12, 4)) == destino          # no mesmo dia não copia de novo
