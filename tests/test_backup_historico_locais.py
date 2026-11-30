import io
import sqlite3
from datetime import date
from pathlib import Path

import pytest

import banco
from mensagem_saidas import unidades
from tests.helpers_web import cliente_logado, token

FIX = Path(__file__).parent / "fixtures" / "ss"


# ---------------------------------------------------------------- backup
@pytest.fixture
def pasta(tmp_path, monkeypatch):
    monkeypatch.setattr(banco, "data_dir", lambda: str(tmp_path))
    monkeypatch.setenv("ADMIN_INICIAL_SENHA", "senha-do-admin-inicial")
    banco.init_db()
    return tmp_path


def test_backup_diario_cria_uma_copia_por_dia(pasta):
    caminho = banco.fazer_backup_diario(date(2026, 11, 29))
    assert Path(caminho).name == "poi_store_2026-11-29.db"
    assert sqlite3.connect(caminho).execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] >= 1
    assert banco.fazer_backup_diario(date(2026, 11, 29)) is None   # já existe hoje


def test_backup_guarda_so_os_30_mais_recentes(pasta):
    import shutil
    shutil.rmtree(pasta / "backups")  # tira o backup de hoje criado pelo init_db
    for dia in range(1, 32):
        banco.fazer_backup_diario(date(2026, 10, dia))
    banco.fazer_backup_diario(date(2026, 11, 1))
    nomes = sorted(p.name for p in (pasta / "backups").iterdir())
    assert len(nomes) == 30 and nomes[-1] == "poi_store_2026-11-01.db" and "poi_store_2026-10-01.db" not in nomes


# ---------------------------------------------------------------- histórico
def _enviar(c, arquivo):
    return c.post("/", data={"csrf_token": token(c, "/"), "arquivo": (io.BytesIO(Path(arquivo).read_bytes()), Path(arquivo).name)},
                  content_type="multipart/form-data")


def test_historico_guarda_mensagem_e_edicoes():
    c = cliente_logado()
    _enviar(c, FIX / "historico_completo_2026-11-27.csv")
    c.post("/mensagem/editar", data={"csrf_token": token(c, "/"), "placa": "PLA-0A01", "texto": "Saída da Matriz as 05:43.", "acao": "salvar"})
    lista = c.get("/historico").get_data(as_text=True)
    assert "27/11/2026" in lista and "1 editada" in lista
    dia = c.get("/historico/2026-11-27").get_data(as_text=True)
    assert "PLA-0A01: Saída da Matriz as 05:43." in dia      # mensagem final
    assert "Saída da Matriz as 05:41." in dia                 # original mostrado ao lado da edição


def test_historico_data_inexistente_volta_para_lista():
    r = cliente_logado().get("/historico/2020-01-01")
    assert r.status_code == 302 and r.headers["Location"].endswith("/historico")


def test_menu_tem_historico():
    assert "Histórico" in cliente_logado().get("/pois").get_data(as_text=True)


# ---------------------------------------------------------------- locais editáveis
CSV_OK = (
    "Nome na SS;Nome na mensagem;Artigo;Tipo;Raio (m);Latitude;Longitude\n"
    "CECOTI MATRIZ | CAMARA FRIA MATRIZ;Matriz;da;Matriz;250;;\n"
    "CD NOVO TESTE;CD Novo em Betim MG;do;CD;300;;\n"
    ";Posto Sem Nome na SS;do;Posto;200;-20,1;-44,2\n"
)


def test_ler_locais_csv():
    locais = unidades.ler_locais_csv(CSV_OK)
    assert [l.nome_exibicao for l in locais] == ["Matriz", "CD Novo em Betim MG", "Posto Sem Nome na SS"]
    assert locais[0].aliases_ss == ("CECOTI MATRIZ", "CAMARA FRIA MATRIZ") and locais[0].genero == "a"
    assert locais[1].tipo == "CD" and locais[1].raio_m == 300
    assert (locais[2].latitude, locais[2].longitude) == (-20.1, -44.2)


@pytest.mark.parametrize("linha,erro", [
    ("X;Y;dos;CD;250;;", "Artigo"),
    ("X;Y;do;Galpão;250;;", "Tipo"),
    ("X;;do;CD;250;;", "Nome na mensagem"),
    (";Y;do;CD;250;;", "Nome na SS ou latitude"),
])
def test_ler_locais_csv_aponta_a_linha_com_erro(linha, erro):
    with pytest.raises(ValueError, match=f"Linha 2.*{erro}"):
        unidades.ler_locais_csv("Nome na SS;Nome na mensagem;Artigo;Tipo;Raio (m);Latitude;Longitude\n" + linha + "\n")


def test_arquivo_padrao_tem_a_lista_fixa_e_e_relido(tmp_path):
    caminho = tmp_path / "locais.csv"
    locais, erro = unidades.locais_atuais(str(tmp_path))
    assert erro is None and caminho.exists() and len(locais) == len(unidades.LOCAIS)
    assert unidades.ler_locais_csv(caminho.read_bytes().decode("cp1252"))[0].nome_exibicao == "Matriz"
    caminho.write_text(CSV_OK, encoding="cp1252")
    assert [l.nome_exibicao for l in unidades.locais_atuais(str(tmp_path))[0]][1] == "CD Novo em Betim MG"
    caminho.write_text("lixo;sem;formato\n1;2;3\n", encoding="cp1252")
    locais, erro = unidades.locais_atuais(str(tmp_path))
    assert erro and len(locais) == len(unidades.LOCAIS)          # arquivo com erro: usa a lista padrão


def test_baixar_e_enviar_locais_pela_tela():
    c = cliente_logado()
    r = c.get("/locais.csv")
    assert r.status_code == 200 and "Nome na mensagem" in r.data.decode("cp1252")
    original = r.data
    r = c.post("/locais", data={"csrf_token": token(c, "/pois"), "arquivo_locais": (io.BytesIO(CSV_OK.encode("cp1252")), "locais.csv")},
               content_type="multipart/form-data")
    assert r.status_code == 302
    assert "CD Novo em Betim MG" in c.get("/locais.csv").data.decode("cp1252")
    ruim = c.post("/locais", data={"csrf_token": token(c, "/pois"), "arquivo_locais": (io.BytesIO(b"X;Y\n"), "x.csv")},
                  content_type="multipart/form-data", follow_redirects=True)
    assert "Nenhuma alteração" in ruim.get_data(as_text=True)
    c.post("/locais", data={"csrf_token": token(c, "/pois"), "arquivo_locais": (io.BytesIO(original), "locais.csv")},
           content_type="multipart/form-data")
