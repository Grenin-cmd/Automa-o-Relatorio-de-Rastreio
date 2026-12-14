"""Acesso ao banco SQLite: criação/migração das tabelas, usuário inicial,
POIs e regras de refinamento (com cache em memória)."""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
import sqlite3
import threading
import uuid
from typing import Any

from werkzeug.security import check_password_hash, generate_password_hash

import seguranca

# Senha padrão antiga, que ficou pública no README/código. Usuários que ainda a
# usam são obrigados a trocá-la no próximo login.
SENHA_PADRAO_LEGADA = "Victor2005@"
ARQUIVO_SENHA_INICIAL = "senha_inicial_admin.txt"

# Lock para proteger o cache em memória de POIs/regras contra condições de corrida
# quando o Flask atende requisições concorrentes (threaded=True).
_CACHE_LOCK = threading.Lock()
_POIS_CACHE: list[dict[str, object]] | None = None
_REGRAS_CACHE: list[dict[str, Any]] | None = None
import config
from config import data_dir


def get_connection():
    db_path = os.path.join(data_dir(), "poi_store.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # WAL reduz bloqueios de escrita/leitura concorrentes e acelera commits;
    # synchronous=NORMAL é seguro em modo WAL e evita fsyncs custosos a cada commit.
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    conn = get_connection()
    try:
        colunas_existentes = {row[1]: row[2] for row in conn.execute("PRAGMA table_info(pois)").fetchall()}
        if colunas_existentes and colunas_existentes.get("id", "").upper() != "TEXT":
            conn.execute("DROP TABLE IF EXISTS pois")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pois (
                id TEXT PRIMARY KEY,
                nome TEXT NOT NULL,
                tipo TEXT,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                cidade TEXT,
                estado TEXT,
                rodovia TEXT,
                raio_metros REAL,
                tempo_parado_seg INTEGER,
                velocidade_maxima_kmh REAL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pois_nome ON pois(nome COLLATE NOCASE);")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS regras_refinamento (
                id TEXT PRIMARY KEY,
                poi_id TEXT,
                categoria TEXT NOT NULL,
                descricao TEXT NOT NULL,
                ativa INTEGER DEFAULT 1,
                criada_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (poi_id) REFERENCES pois(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_regras_ativa ON regras_refinamento(ativa);")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS usuarios (
                id TEXT PRIMARY KEY,
                nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
                senha_hash TEXT NOT NULL,
                pode_cadastrar_usuarios INTEGER NOT NULL DEFAULT 0,
                ativo INTEGER NOT NULL DEFAULT 1,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        colunas_usuarios = {row[1] for row in conn.execute("PRAGMA table_info(usuarios)").fetchall()}
        if "deve_trocar_senha" not in colunas_usuarios:
            conn.execute("ALTER TABLE usuarios ADD COLUMN deve_trocar_senha INTEGER NOT NULL DEFAULT 0")
        # Permissões por função (quem já gerenciava usuários ganha todas; os demais começam sem)
        for coluna in ("pode_editar_cadastros", "pode_configurar"):
            if coluna not in colunas_usuarios:
                conn.execute(f"ALTER TABLE usuarios ADD COLUMN {coluna} INTEGER NOT NULL DEFAULT 0")
                conn.execute(f"UPDATE usuarios SET {coluna} = 1 WHERE pode_cadastrar_usuarios = 1")
        if "tema" not in colunas_usuarios:
            conn.execute("ALTER TABLE usuarios ADD COLUMN tema TEXT NOT NULL DEFAULT 'claro'")

        criar_admin_inicial_se_necessario(conn)
        forcar_troca_de_senha_padrao_legada(conn)
        _criar_tabelas_supervisores(conn)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS historico_supervisores (data TEXT PRIMARY KEY, arquivo TEXT, linhas TEXT NOT NULL,"
            " edicoes TEXT NOT NULL DEFAULT '{}', nomes TEXT NOT NULL DEFAULT '{}', usuario TEXT, atualizado_em TEXT NOT NULL)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS historico_mensagens (
                data TEXT PRIMARY KEY,
                arquivo TEXT,
                linhas TEXT NOT NULL,
                edicoes TEXT NOT NULL DEFAULT '{}',
                usuario TEXT,
                atualizado_em TEXT NOT NULL
            )
            """
        )
        for tabela in ("historico_mensagens", "historico_supervisores"):
            cols_h = {r[1] for r in conn.execute(f"PRAGMA table_info({tabela})").fetchall()}
            if "originais" not in cols_h:
                conn.execute(f"ALTER TABLE {tabela} ADD COLUMN originais TEXT NOT NULL DEFAULT '{{}}'")
            if "lugares" not in cols_h:
                conn.execute(f"ALTER TABLE {tabela} ADD COLUMN lugares TEXT NOT NULL DEFAULT '{{}}'")
        conn.commit()
    finally:
        conn.close()
    aplicar_pedido_de_redefinicao()
    try:
        fazer_backup_diario()
    except Exception as erro:  # backup nunca impede o sistema de abrir
        print(f"[Backup] Falha ao criar o backup diário: {erro}")


def criar_admin_inicial_se_necessario(conn: sqlite3.Connection) -> None:
    """Cria o primeiro administrador apenas quando não existe nenhum usuário.
    Nome e senha vêm de ADMIN_INICIAL_USUARIO / ADMIN_INICIAL_SENHA; sem senha
    definida, uma senha aleatória é gerada, exibida no console e gravada em
    `senha_inicial_admin.txt`. A troca é obrigatória no primeiro login."""
    existe_usuario = conn.execute("SELECT 1 FROM usuarios LIMIT 1").fetchone()
    if existe_usuario:
        return

    nome = os.environ.get("ADMIN_INICIAL_USUARIO", "").strip() or "admin"
    senha = os.environ.get("ADMIN_INICIAL_SENHA", "")
    senha_gerada = not senha
    if senha_gerada:
        senha = seguranca.gerar_senha_temporaria()

    conn.execute(
        "INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios, pode_editar_cadastros, pode_configurar, deve_trocar_senha)"
        " VALUES (?, ?, ?, 1, 1, 1, 1)",
        (uuid.uuid4().hex, nome, generate_password_hash(senha)),
    )

    if senha_gerada:
        caminho = os.path.join(pasta_visivel(), ARQUIVO_SENHA_INICIAL)
        fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"Usuario: {nome}\nSenha temporaria: {senha}\n")
        print(
            "\n" + "=" * 60 +
            f"\n  Usuário administrador criado: {nome}"
            f"\n  Senha temporária: {senha}"
            f"\n  (também salva em {caminho})"
            "\n  Troque a senha no primeiro acesso."
            "\n" + "=" * 60 + "\n"
        )


def pasta_visivel() -> str:
    """Ao lado do executável (onde o usuário procura a senha temporária); fora dele, a pasta de dados."""
    return config.pasta_visivel() if getattr(sys, "frozen", False) else data_dir()


ARQUIVOS_PEDIDO_REDEFINICAO = ("redefinir_senha.txt", "redefinir_senha.txt.txt")
ARQUIVO_RESULTADO_REDEFINICAO = "redefinir_senha_resultado.txt"


def _ler_texto_local(caminho: str) -> str:
    dados = open(caminho, "rb").read()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return dados.decode(encoding)
        except UnicodeDecodeError:
            continue
    return ""


def aplicar_pedido_de_redefinicao() -> None:
    """Recuperação de acesso pelo computador onde o sistema roda: se existir
    `redefinir_senha.txt` (com o nome do usuário) na pasta do programa, a senha
    desse usuário vira uma senha temporária, exibida no console e salva em
    `senha_inicial_admin.txt`; a troca é obrigatória no próximo login.
    Só quem tem acesso à pasta do programa consegue usar (o mesmo acesso que já
    permite mexer no banco)."""
    pedido = next((os.path.join(p, n) for p in dict.fromkeys((pasta_visivel(), data_dir()))
                   for n in ARQUIVOS_PEDIDO_REDEFINICAO if os.path.exists(os.path.join(p, n))), None)
    if pedido is None:
        return
    pasta = os.path.dirname(pedido)
    nome = next((linha.strip() for linha in _ler_texto_local(pedido).splitlines() if linha.strip()), "")
    try:
        os.unlink(pedido)
    except OSError:
        pass

    conn = get_connection()
    try:
        row = conn.execute("SELECT id, nome FROM usuarios WHERE nome = ? COLLATE NOCASE", (nome,)).fetchone() if nome else None
        if row is None:
            with open(os.path.join(pasta, ARQUIVO_RESULTADO_REDEFINICAO), "w", encoding="utf-8") as fh:
                fh.write(f"Usuário '{nome}' não encontrado. Nenhuma senha foi alterada.\n"
                         "Escreva no arquivo redefinir_senha.txt o nome exatamente como é usado no login.\n")
            print(f"[Recuperação de acesso] Usuário '{nome}' não encontrado; nada foi alterado.")
            return
        senha = seguranca.gerar_senha_temporaria()
        conn.execute("UPDATE usuarios SET senha_hash = ?, deve_trocar_senha = 1, ativo = 1 WHERE id = ?",
                     (generate_password_hash(senha), row["id"]))
        conn.commit()
    finally:
        conn.close()

    caminho = os.path.join(pasta, ARQUIVO_SENHA_INICIAL)
    fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(f"Usuario: {row['nome']}\nSenha temporaria: {senha}\n")
    resultado = os.path.join(pasta, ARQUIVO_RESULTADO_REDEFINICAO)
    if os.path.exists(resultado):
        os.unlink(resultado)
    print("\n" + "=" * 60 +
          f"\n  Senha de {row['nome']} redefinida."
          f"\n  Senha temporária: {senha}"
          f"\n  (também salva em {caminho})"
          "\n  Troque a senha no próximo acesso."
          "\n" + "=" * 60 + "\n")


def forcar_troca_de_senha_padrao_legada(conn: sqlite3.Connection) -> None:
    rows = conn.execute(
        "SELECT id, senha_hash FROM usuarios WHERE deve_trocar_senha = 0 AND ativo = 1"
    ).fetchall()
    for row in rows:
        try:
            usa_padrao = check_password_hash(row["senha_hash"], SENHA_PADRAO_LEGADA)
        except (ValueError, TypeError):
            usa_padrao = False
        if usa_padrao:
            conn.execute("UPDATE usuarios SET deve_trocar_senha = 1 WHERE id = ?", (row["id"],))


def remover_arquivo_senha_inicial(nome_usuario: str) -> None:
    """Apaga o arquivo da senha inicial só quando quem trocou a senha é o próprio
    administrador inicial (antes, a troca de senha de qualquer usuário apagava)."""
    caminho = os.path.join(pasta_visivel(), ARQUIVO_SENHA_INICIAL)
    try:
        with open(caminho, encoding="utf-8") as fh:
            primeira = fh.readline().strip()
    except OSError:
        return
    if primeira.lower() != f"usuario: {nome_usuario}".lower():
        return
    try:
        os.unlink(caminho)
    except OSError:
        pass


def get_regras_ativas() -> list[dict[str, Any]]:
    """Retorna as regras ativas, usando um cache em memória para evitar reabrir o
    SQLite em toda requisição (a rota `/` e o context_processor chamam isto com
    frequência). O cache é invalidado sempre que uma regra é criada/excluída."""
    global _REGRAS_CACHE
    with _CACHE_LOCK:
        if _REGRAS_CACHE is not None:
            return list(_REGRAS_CACHE)

    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM regras_refinamento WHERE ativa = 1 ORDER BY criada_em DESC"
        ).fetchall()
        regras = [dict(row) for row in rows]
    finally:
        conn.close()

    with _CACHE_LOCK:
        _REGRAS_CACHE = regras
    return list(regras)


CATEGORIA_MENSAGEM = "MENSAGEM"   # regras aplicadas às mensagens do dia (carretas e supervisores)


def regras_do_relatorio() -> list[dict[str, Any]]:
    return [r for r in get_regras_ativas() if r.get("categoria") != CATEGORIA_MENSAGEM]


def regras_da_mensagem() -> list[dict[str, Any]]:
    return [r for r in get_regras_ativas() if r.get("categoria") == CATEGORIA_MENSAGEM]


def sugestoes_ignoradas() -> set[str]:
    conn = get_connection()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS sugestoes_ignoradas (chave TEXT PRIMARY KEY, em TEXT NOT NULL)")
        return {r["chave"] for r in conn.execute("SELECT chave FROM sugestoes_ignoradas").fetchall()}
    finally:
        conn.close()


def ignorar_sugestao(chave: str) -> None:
    conn = get_connection()
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS sugestoes_ignoradas (chave TEXT PRIMARY KEY, em TEXT NOT NULL)")
        conn.execute("INSERT OR REPLACE INTO sugestoes_ignoradas (chave, em) VALUES (?, ?)", (chave, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()


def invalidar_cache_regras() -> None:
    global _REGRAS_CACHE
    with _CACHE_LOCK:
        _REGRAS_CACHE = None


def invalidar_cache_pois() -> None:
    global _POIS_CACHE
    with _CACHE_LOCK:
        _POIS_CACHE = None


def adicionar_regra(descricao: str, categoria: str = "GERAL", poi_id: str | None = None) -> str:
    regra_id = uuid.uuid4().hex
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO regras_refinamento (id, poi_id, categoria, descricao, ativa)
            VALUES (?, ?, ?, ?, 1)
            """,
            (regra_id, poi_id, categoria, descricao),
        )
        conn.commit()
        return regra_id
    finally:
        conn.close()
        invalidar_cache_regras()


def get_saved_pois() -> list[dict[str, object]]:
    """Retorna os POIs salvos, usando um cache em memória. Com uma base de 16k+
    POIs, evitar reabrir o SQLite e re-serializar as linhas em toda requisição
    (rota `/` GET/POST + context_processor) é o ganho de performance mais direto."""
    global _POIS_CACHE
    with _CACHE_LOCK:
        if _POIS_CACHE is not None:
            return list(_POIS_CACHE)

    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM pois ORDER BY nome COLLATE NOCASE").fetchall()
        pois = [dict(row) for row in rows]
    finally:
        conn.close()

    with _CACHE_LOCK:
        _POIS_CACHE = pois
    return list(pois)


def save_saved_pois(pois: list[dict[str, object]]) -> None:
    conn = get_connection()
    try:
        conn.execute("DELETE FROM pois")
        conn.executemany(
            """
            INSERT INTO pois (id, nome, tipo, latitude, longitude, cidade, estado, rodovia, raio_metros, tempo_parado_seg, velocidade_maxima_kmh)
            VALUES (:id, :nome, :tipo, :latitude, :longitude, :cidade, :estado, :rodovia, :raio_metros, :tempo_parado_seg, :velocidade_maxima_kmh)
            """,
            pois,
        )
        conn.commit()
    finally:
        conn.close()
    invalidar_cache_pois()




# ---------------------------------------------------------------------------
# Backup diário do banco
# ---------------------------------------------------------------------------
PASTA_BACKUPS = "backups"
BACKUPS_MANTIDOS = 30


def fazer_backup_diario(hoje: date | None = None) -> str | None:
    """Cópia do banco em backups/poi_store_AAAA-MM-DD.db (uma por dia), mantendo
    as 30 mais recentes. Retorna o caminho criado, ou None se já existia."""
    hoje = hoje or date.today()
    pasta = os.path.join(data_dir(), PASTA_BACKUPS)
    os.makedirs(pasta, exist_ok=True)
    destino = os.path.join(pasta, f"poi_store_{hoje:%Y-%m-%d}.db")
    if os.path.exists(destino):
        return None
    origem = get_connection()
    copia = sqlite3.connect(destino)
    try:
        origem.backup(copia)  # cópia consistente mesmo com o sistema em uso
    finally:
        copia.close()
        origem.close()
    antigos = sorted(n for n in os.listdir(pasta) if n.startswith("poi_store_") and n.endswith(".db"))
    for nome in antigos[:-BACKUPS_MANTIDOS]:
        try:
            os.unlink(os.path.join(pasta, nome))
        except OSError:
            pass
    return destino


# ---------------------------------------------------------------------------
# Histórico da Mensagem do dia
# ---------------------------------------------------------------------------
_TABELAS_HISTORICO = {"carretas": "historico_mensagens", "supervisores": "historico_supervisores"}


def salvar_historico(data_mensagem: date, arquivo: str, linhas: dict[str, str], edicoes: dict[str, str], usuario: str,
                     tipo: str = "carretas", nomes: dict[str, str] | None = None,
                     originais: dict[str, str] | None = None, lugares: dict[str, str] | None = None) -> None:
    """linhas: como o sistema mostrou (já com correções aprendidas e regras); originais: o texto
    antes delas, só das linhas que mudaram; lugares: placa -> célula (~500 m) de que a linha fala
    (o aprendizado só repete uma correção na mesma placa e no mesmo lugar)."""
    tabela = _TABELAS_HISTORICO[tipo]
    colunas = "data, arquivo, linhas, edicoes, usuario, atualizado_em, originais, lugares" + (", nomes" if tipo == "supervisores" else "")
    valores = [data_mensagem.isoformat(), arquivo, json.dumps(linhas, ensure_ascii=False), json.dumps(edicoes, ensure_ascii=False),
               usuario, datetime.now().strftime("%Y-%m-%d %H:%M"), json.dumps(originais or {}, ensure_ascii=False),
               json.dumps({p: c for p, c in (lugares or {}).items() if c}, ensure_ascii=False)]
    if tipo == "supervisores":
        valores.append(json.dumps(nomes or {}, ensure_ascii=False))
    atualiza = ", ".join(f"{c}=excluded.{c}" for c in colunas.split(", ")[1:])
    conn = get_connection()
    try:
        conn.execute(
            f"INSERT INTO {tabela} ({colunas}) VALUES ({', '.join('?' for _ in valores)}) ON CONFLICT(data) DO UPDATE SET {atualiza}",
            valores,
        )
        conn.commit()
    finally:
        conn.close()


def _historico_de(row) -> dict[str, Any]:
    linhas, edicoes = json.loads(row["linhas"]), json.loads(row["edicoes"] or "{}")
    nomes = json.loads(row["nomes"]) if "nomes" in row.keys() and row["nomes"] else {}
    originais = json.loads(row["originais"]) if "originais" in row.keys() and row["originais"] else {}
    lugares = json.loads(row["lugares"]) if "lugares" in row.keys() and row["lugares"] else {}
    return {"data": date.fromisoformat(row["data"]), "arquivo": row["arquivo"], "linhas": linhas, "edicoes": edicoes, "nomes": nomes,
            "originais": originais, "lugares": lugares,
            "usuario": row["usuario"], "atualizado_em": row["atualizado_em"],
            "n_placas": len(linhas), "n_editadas": sum(1 for p in edicoes if p in linhas)}


def listar_historico(tipo: str = "carretas") -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        rows = conn.execute(f"SELECT * FROM {_TABELAS_HISTORICO[tipo]} ORDER BY data DESC").fetchall()
    finally:
        conn.close()
    return [_historico_de(r) for r in rows]


def obter_historico(data_iso: str, tipo: str = "carretas") -> dict[str, Any] | None:
    conn = get_connection()
    try:
        row = conn.execute(f"SELECT * FROM {_TABELAS_HISTORICO[tipo]} WHERE data = ?", (data_iso,)).fetchone()
    finally:
        conn.close()
    return _historico_de(row) if row else None


# ---------------------------------------------------------------------------
# Supervisores e vínculo supervisor ↔ veículo
# ---------------------------------------------------------------------------
def _criar_tabelas_supervisores(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS supervisores (id TEXT PRIMARY KEY, nome TEXT NOT NULL UNIQUE COLLATE NOCASE)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vinculos_supervisor (placa TEXT PRIMARY KEY, "
        "supervisor_id TEXT NOT NULL REFERENCES supervisores(id) ON DELETE CASCADE, atualizado_em TEXT NOT NULL)"
    )
    conn.execute("CREATE TABLE IF NOT EXISTS residencias_placa (placa TEXT PRIMARY KEY, lat REAL, lon REAL, "
                 "cidade TEXT, uf TEXT, atualizado_em TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS metricas_diarias (data TEXT NOT NULL, placa TEXT NOT NULL, tipo TEXT, "
                 "pico REAL, excesso_min REAL, faixas INTEGER, km REAL, mov_min REAL, atencao REAL, nivel TEXT, motivo TEXT, "
                 "saida TEXT, PRIMARY KEY (data, placa))")
    colunas_m = {r[1] for r in conn.execute("PRAGMA table_info(metricas_diarias)").fetchall()}
    for coluna, tipo in (("episodios", "INTEGER"), ("maior_excesso", "TEXT"), ("sem_poi", "INTEGER"), ("limite", "REAL"),
                         ("paradas_sem_poi", "TEXT"), ("motor_min", "REAL")):
        if coluna not in colunas_m:
            conn.execute(f"ALTER TABLE metricas_diarias ADD COLUMN {coluna} {tipo}")
    conn.execute("CREATE TABLE IF NOT EXISTS habitos_locais (placa TEXT NOT NULL, celula TEXT NOT NULL, nome TEXT, "
                 "cidade TEXT, uf TEXT, visitas INTEGER NOT NULL DEFAULT 0, ultima TEXT, PRIMARY KEY (placa, celula))")
    conn.execute("CREATE TABLE IF NOT EXISTS hoteis_placa (placa TEXT NOT NULL, cidade TEXT NOT NULL, nome TEXT NOT NULL, "
                 "atualizado_em TEXT NOT NULL, PRIMARY KEY (placa, cidade))")


def _placa(placa: str) -> str:
    return " ".join(str(placa).split()).upper()


def salvar_supervisor(nome: str, supervisor_id: str | None = None) -> str:
    nome = " ".join(str(nome).split())
    if not nome:
        raise ValueError("Informe o nome do supervisor.")
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        try:
            if supervisor_id:
                conn.execute("UPDATE supervisores SET nome = ? WHERE id = ?", (nome, supervisor_id))
            else:
                supervisor_id = uuid.uuid4().hex
                conn.execute("INSERT INTO supervisores (id, nome) VALUES (?, ?)", (supervisor_id, nome))
        except sqlite3.IntegrityError:
            raise ValueError(f"Já existe um supervisor chamado {nome}.") from None
        conn.commit()
    finally:
        conn.close()
    return supervisor_id


def excluir_supervisor(supervisor_id: str) -> None:
    conn = get_connection()
    try:
        conn.execute("DELETE FROM vinculos_supervisor WHERE supervisor_id = ?", (supervisor_id,))
        conn.execute("DELETE FROM supervisores WHERE id = ?", (supervisor_id,))
        conn.commit()
    finally:
        conn.close()


def vincular_placa(placa: str, supervisor_id: str) -> None:
    """Liga a placa ao supervisor (substitui o vínculo anterior, se houver)."""
    placa = _placa(placa)
    if not placa:
        raise ValueError("Informe a placa.")
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        if conn.execute("SELECT 1 FROM supervisores WHERE id = ?", (supervisor_id,)).fetchone() is None:
            raise ValueError("Supervisor não encontrado.")
        conn.execute(
            "INSERT INTO vinculos_supervisor (placa, supervisor_id, atualizado_em) VALUES (?, ?, ?)"
            " ON CONFLICT(placa) DO UPDATE SET supervisor_id = excluded.supervisor_id, atualizado_em = excluded.atualizado_em",
            (placa, supervisor_id, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()
    finally:
        conn.close()


def desvincular_placa(placa: str) -> None:
    conn = get_connection()
    try:
        conn.execute("DELETE FROM vinculos_supervisor WHERE placa = ?", (_placa(placa),))
        conn.commit()
    finally:
        conn.close()


def listar_supervisores() -> list[dict[str, Any]]:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        sups = [dict(r) for r in conn.execute("SELECT id, nome FROM supervisores ORDER BY nome COLLATE NOCASE")]
        vinc = conn.execute("SELECT placa, supervisor_id, atualizado_em FROM vinculos_supervisor ORDER BY placa").fetchall()
    finally:
        conn.close()
    for s in sups:
        s["placas"] = [v["placa"] for v in vinc if v["supervisor_id"] == s["id"]]
        s["vinculos"] = [dict(v) for v in vinc if v["supervisor_id"] == s["id"]]
    return sups


def nomes_por_placa() -> dict[str, str]:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        rows = conn.execute(
            "SELECT v.placa, s.nome FROM vinculos_supervisor v JOIN supervisores s ON s.id = v.supervisor_id"
        ).fetchall()
    finally:
        conn.close()
    return {r["placa"]: r["nome"] for r in rows}


# ---------------------------------------------------------------------------
# Residências aprendidas (POI "Residência ..." da SS) e hotéis lembrados das edições
# ---------------------------------------------------------------------------
def residencias_conhecidas() -> dict[str, dict]:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        rows = conn.execute("SELECT placa, lat, lon, cidade, uf FROM residencias_placa").fetchall()
    finally:
        conn.close()
    return {r["placa"]: {"lat": r["lat"], "lon": r["lon"], "cidade": r["cidade"] or "", "uf": r["uf"] or ""} for r in rows}


def salvar_residencias(residencias: dict[str, dict]) -> None:
    if not residencias:
        return
    agora = datetime.now().isoformat(timespec="seconds")
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        for placa, r in residencias.items():
            antiga = conn.execute("SELECT lat, lon FROM residencias_placa WHERE placa = ?", (_placa(placa),)).fetchone()
            lat, lon = r.get("lat"), r.get("lon")
            if lat is None and antiga is not None:   # planilha sem coordenadas não apaga as que já se sabia
                lat, lon = antiga["lat"], antiga["lon"]
            conn.execute("INSERT OR REPLACE INTO residencias_placa (placa, lat, lon, cidade, uf, atualizado_em) VALUES (?, ?, ?, ?, ?, ?)",
                         (_placa(placa), lat, lon, r.get("cidade") or "", r.get("uf") or "", agora))
        conn.commit()
    finally:
        conn.close()


def _chave_cidade(cidade: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKD", " ".join(str(cidade).split())).encode("ascii", "ignore").decode().upper()


def hoteis_conhecidos() -> dict[tuple[str, str], str]:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        rows = conn.execute("SELECT placa, cidade, nome FROM hoteis_placa").fetchall()
    finally:
        conn.close()
    return {(r["placa"], r["cidade"]): r["nome"] for r in rows}


def salvar_hotel(placa: str, cidade: str, nome: str) -> None:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        conn.execute("INSERT OR REPLACE INTO hoteis_placa (placa, cidade, nome, atualizado_em) VALUES (?, ?, ?, ?)",
                     (_placa(placa), _chave_cidade(cidade), " ".join(nome.split()), datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()


def importar_vinculos_de_mensagem(texto: str) -> tuple[int, int]:
    """Lê linhas "PLACA Nome: ..." de uma mensagem dos supervisores já enviada e cadastra
    supervisores e vínculos. Retorna (supervisores novos, placas vinculadas)."""
    import re
    padrao = re.compile(r"^\s*([A-Z]{3}-?\d[A-Z0-9]\d{2})\s+([^:]+?)\s*:", re.IGNORECASE)
    pares = []
    for linha in str(texto).splitlines():
        m = padrao.match(linha.strip().strip("*"))
        if m:
            pares.append((m.group(1).upper(), " ".join(m.group(2).split())))
    if not pares:
        raise ValueError("Nenhuma linha no formato \"PLACA Nome: ...\" foi encontrada.")
    existentes = {s["nome"].casefold(): s["id"] for s in listar_supervisores()}
    novos = 0
    for placa, nome in pares:
        sid = existentes.get(nome.casefold())
        if sid is None:
            sid = salvar_supervisor(nome)
            existentes[nome.casefold()] = sid
            novos += 1
        vincular_placa(placa, sid)
    return novos, len(pares)


# ---------------------------------------------------------------------------
# Hábitos por placa (lugares onde cada placa costuma parar)
# ---------------------------------------------------------------------------
def registrar_habitos(visitas: list[dict], dia: date) -> int:
    """visitas: [{placa, celula, nome, cidade, uf}] de UMA planilha. Conta no máximo uma
    visita por placa/lugar/dia (reenviar a mesma planilha não infla os números)."""
    conn = get_connection()
    novos = 0
    try:
        _criar_tabelas_supervisores(conn)
        for v in {(v["placa"], v["celula"]): v for v in visitas}.values():
            row = conn.execute("SELECT visitas, ultima FROM habitos_locais WHERE placa = ? AND celula = ?",
                               (v["placa"], v["celula"])).fetchone()
            if row is None:
                conn.execute("INSERT INTO habitos_locais (placa, celula, nome, cidade, uf, visitas, ultima) VALUES (?, ?, ?, ?, ?, 1, ?)",
                             (v["placa"], v["celula"], v.get("nome"), v.get("cidade"), v.get("uf"), dia.isoformat()))
                novos += 1
            elif (row["ultima"] or "")[:10] != dia.isoformat():
                conn.execute("UPDATE habitos_locais SET visitas = visitas + 1, ultima = ?, nome = COALESCE(?, nome) WHERE placa = ? AND celula = ?",
                             (max(dia.isoformat(), row["ultima"] or ""), v.get("nome"), v["placa"], v["celula"]))
        conn.commit()
    finally:
        conn.close()
    return novos


def habitos_da_placa(placa: str) -> dict[str, dict]:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        rows = conn.execute("SELECT * FROM habitos_locais WHERE placa = ?", (placa,)).fetchall()
    finally:
        conn.close()
    return {r["celula"]: dict(r) for r in rows}


# ---------------------------------------------------------------------------
# Números de cada dia por placa (para a visão "Semana" do Dashboard)
# ---------------------------------------------------------------------------
def salvar_metricas_dia(dia: date, linhas: list[dict]) -> None:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        for m in linhas:
            conn.execute("INSERT OR REPLACE INTO metricas_diarias (data, placa, tipo, pico, excesso_min, faixas, km, mov_min, atencao,"
                         " nivel, motivo, saida, episodios, maior_excesso, sem_poi, limite, paradas_sem_poi, motor_min)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (dia.isoformat(), m["placa"], m.get("tipo"), m.get("pico"), m.get("excesso_min"), m.get("faixas"),
                          m.get("km"), m.get("mov_min"), m.get("atencao"), m.get("nivel"), m.get("motivo"), m.get("saida"),
                          m.get("episodios"), json.dumps(m.get("maior_excesso"), ensure_ascii=False) if m.get("maior_excesso") else None,
                          m.get("sem_poi"), m.get("limite"),
                          json.dumps(m.get("paradas_sem_poi"), ensure_ascii=False) if m.get("paradas_sem_poi") else None,
                          m.get("motor_min")))
        conn.commit()
    finally:
        conn.close()


def metricas_desde(inicio: date) -> list[dict]:
    conn = get_connection()
    try:
        _criar_tabelas_supervisores(conn)
        rows = conn.execute("SELECT * FROM metricas_diarias WHERE data >= ? ORDER BY data, placa", (inicio.isoformat(),)).fetchall()
    finally:
        conn.close()
    saida = []
    for r in rows:
        d = dict(r)
        for campo in ("maior_excesso", "paradas_sem_poi"):
            try:
                d[campo] = json.loads(d[campo]) if d.get(campo) else None
            except (TypeError, ValueError):
                d[campo] = None
        saida.append(d)
    return saida
