from __future__ import annotations

import io
from io import BytesIO
import csv
import gzip
import hashlib
import math
import os
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from collections import OrderedDict
import unicodedata
import uuid
import webbrowser
from functools import wraps
from typing import Any
# ====== NOVO SISTEMA DE RASTREAMENTO (ADICIONE ISTO) ======
from leitor_universal import ler_rastreamento
from adaptador_compatibilidade import AdaptadorParaRastreamento
# ========================================================

from dotenv import load_dotenv

from veiculos_service import VeiculosService

# Lock para proteger o cache em memória de POIs/regras contra condições de corrida
# quando o Flask atende requisições concorrentes (threaded=True).
_CACHE_LOCK = threading.Lock()
_POIS_CACHE: list[dict[str, object]] | None = None
_POIS_CACHE_REVISION = 0
_REGRAS_CACHE: list[dict[str, Any]] | None = None
_ANALYZER_CACHE: OrderedDict[tuple[int, float, tuple[tuple[str, ...], ...]], Any] = OrderedDict()
_DATAFRAME_CACHE: OrderedDict[str, tuple[Any, int]] = OrderedDict()
_DATAFRAME_CACHE_BYTES = 0
_FILE_HASH_CACHE: OrderedDict[str, tuple[int, int, int, str]] = OrderedDict()
_SIDEBAR_METADATA_CACHE: OrderedDict[str, tuple[dict[str, str], str]] = OrderedDict()
_VEICULOS_SERVICE = VeiculosService()
_MAX_UPLOAD_BYTES = 100 * 1024 * 1024
_MAX_DATA_ROWS = 500_000
_DATAFRAME_CACHE_MAX_BYTES = 256 * 1024 * 1024

# 1. Carrega o .env antes de qualquer import de agente
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

env_path = os.path.join(BASE_DIR, ".env")
load_dotenv(dotenv_path=env_path, override=False)

# 2. Imports das bibliotecas e Flask
import numpy as np
import pandas as pd
from flask import Flask, flash, g, has_request_context, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from docx import Document  # type: ignore[reportMissingImports]
except ImportError:  # pragma: no cover
    Document = None

# 3. Módulos do sistema (agora seguros, com a chave do Gemini já carregada)
from analisador_rastreio import RastreamentoAnalyzer
from analise_conducao import analisar_conducao, comparar_placas, pergunta_relacionada, responder_com_dados
from dispositivos_service import normalizar_payload_dispositivo
from veiculos_service import VeiculosService
try:
    from agente_refinamento import agente_ia
except (ImportError, Exception) as e:
    print(f"[AVISO] Falha ao importar agente_ia: {e}")
    agente_ia = None

import auditoria_roteiro


def _ia_disponivel() -> bool:
    return bool(agente_ia and agente_ia.enabled and agente_ia.configured)


def _mensagem_erro_ia(mensagem_fallback: str = "O relatório original continua disponível.") -> str:
    codigo = agente_ia.last_error if agente_ia else None
    if codigo == "quota":
        motivo = "limite de uso atingido"
    elif codigo == "timeout":
        motivo = "tempo limite atingido"
    elif codigo in {"disabled", "credentials", "sdk"}:
        motivo = "IA desativada ou sem credenciais"
    else:
        motivo = "falha temporária no serviço"
    return f"Não foi possível refinar com IA ({motivo}). {mensagem_fallback}"


def _template_folder() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "templates")  # type: ignore[attr-defined]
    return "templates"


app = Flask(__name__, template_folder=_template_folder())
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or os.urandom(32)
app.config["MAX_CONTENT_LENGTH"] = _MAX_UPLOAD_BYTES


@app.before_request
def _start_request_timer():
    g._request_started_at = time.perf_counter()
    g._stage_timings = {}


def _measure(label: str, function, *args, **kwargs):
    started = time.perf_counter()
    try:
        return function(*args, **kwargs)
    finally:
        if has_request_context():
            timings = getattr(g, "_stage_timings", None)
            if timings is not None:
                timings[label] = timings.get(label, 0.0) + (time.perf_counter() - started) * 1000


def _render_page(*args, **kwargs):
    return _measure("template_render", render_template, *args, **kwargs)


@app.after_request
def _record_request_performance(response):
    started = getattr(g, "_request_started_at", None)
    if started is None:
        return response
    timings = getattr(g, "_stage_timings", {})
    response_bytes = 0
    if not response.direct_passthrough:
        response_bytes = len(response.get_data())
        response.headers["X-Response-Bytes"] = str(response_bytes)
        if (
            "gzip" in request.headers.get("Accept-Encoding", "").lower()
            and response_bytes >= 1024
            and response.mimetype in {"text/html", "application/json", "text/plain"}
            and "Content-Encoding" not in response.headers
        ):
            compression_started = time.perf_counter()
            response.set_data(gzip.compress(response.get_data(), compresslevel=5))
            timings["gzip"] = (time.perf_counter() - compression_started) * 1000
            response.headers["Content-Encoding"] = "gzip"
            response.headers["Vary"] = "Accept-Encoding"
    total_ms = (time.perf_counter() - started) * 1000
    server_timing = [f"{name};dur={duration:.1f}" for name, duration in timings.items()]
    server_timing.append(f"app;dur={total_ms:.1f}")
    response.headers["Server-Timing"] = ", ".join(server_timing)
    app.logger.info(
        "performance method=%s path=%s server_ms=%.1f response_bytes=%d stages=%s",
        request.method,
        request.path,
        total_ms,
        response_bytes,
        ",".join(f"{name}:{duration:.1f}ms" for name, duration in timings.items()),
    )
    return response


@app.errorhandler(413)
def _upload_too_large(_error):
    return (
        "O arquivo excede o limite de 100 MB. Divida a planilha em arquivos menores e tente novamente.",
        413,
        {"Content-Type": "text/plain; charset=utf-8"},
    )


def _persistent_data_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

def _get_db_connection():
    db_path = os.path.join(_persistent_data_dir(), "poi_store.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # WAL reduz bloqueios de escrita/leitura concorrentes e acelera commits;
    # synchronous=NORMAL é seguro em modo WAL e evita fsyncs custosos a cada commit.
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _init_poi_db() -> None:
    conn = _get_db_connection()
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
        usuario_inicial = conn.execute(
            "SELECT id FROM usuarios WHERE nome = ? COLLATE NOCASE", ("Victor",)
        ).fetchone()
        if usuario_inicial is None:
            conn.execute(
                "INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios) VALUES (?, ?, ?, 1)",
                (uuid.uuid4().hex, "Victor", generate_password_hash("Victor2005@")),
            )
        conn.commit()
    finally:
        conn.close()


_init_poi_db()


def _usuario_atual() -> dict[str, Any] | None:
    usuario_id = session.get("usuario_id")
    if not usuario_id:
        return None
    conn = _get_db_connection()
    try:
        row = conn.execute(
            "SELECT id, nome, pode_cadastrar_usuarios FROM usuarios WHERE id = ? AND ativo = 1",
            (usuario_id,),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def _login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if _usuario_atual() is None:
            return redirect(url_for("login", proxima=request.path))
        return view(*args, **kwargs)

    return wrapped


def _usuarios_required(view):
    @wraps(view)
    @_login_required
    def wrapped(*args, **kwargs):
        usuario = _usuario_atual()
        if not usuario or not usuario["pode_cadastrar_usuarios"]:
            flash("Você não tem permissão para cadastrar usuários.", "warning")
            return redirect(url_for("configuracoes"))
        return view(*args, **kwargs)

    return wrapped


@app.route("/login", methods=["GET", "POST"])
def login():
    if _usuario_atual() is not None:
        return redirect(request.args.get("proxima") or url_for("index"))

    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        senha = request.form.get("senha", "")
        conn = _get_db_connection()
        try:
            usuario = conn.execute(
                "SELECT id, nome, senha_hash FROM usuarios WHERE nome = ? COLLATE NOCASE AND ativo = 1",
                (nome,),
            ).fetchone()
        finally:
            conn.close()

        if usuario and check_password_hash(usuario["senha_hash"], senha):
            session.clear()
            session["usuario_id"] = usuario["id"]
            return redirect(request.args.get("proxima") or url_for("index"))
        flash("Nome ou senha inválidos.", "danger")

    return _render_page("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


def _get_regras_ativas() -> list[dict[str, Any]]:
    """Retorna as regras ativas, usando um cache em memória para evitar reabrir o
    SQLite em toda requisição (a rota `/` e o context_processor chamam isto com
    frequência). O cache é invalidado sempre que uma regra é criada/excluída."""
    global _REGRAS_CACHE
    with _CACHE_LOCK:
        if _REGRAS_CACHE is not None:
            return list(_REGRAS_CACHE)

    conn = _get_db_connection()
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


def _invalidar_cache_regras() -> None:
    global _REGRAS_CACHE
    with _CACHE_LOCK:
        _REGRAS_CACHE = None


def _invalidar_cache_pois() -> None:
    global _POIS_CACHE, _POIS_CACHE_REVISION
    with _CACHE_LOCK:
        _POIS_CACHE = None
        _POIS_CACHE_REVISION += 1
        _ANALYZER_CACHE.clear()


@app.context_processor
def inject_globais():
    # Reaproveita o cache em memória de POIs (já povoado por _get_saved_pois) em vez
    # de disparar uma segunda consulta ao SQLite em toda renderização de template.
    try:
        pois = [] if request.endpoint == "index" else _get_saved_pois()
        conn = _get_db_connection()
        try:
            pois_count = conn.execute("SELECT COUNT(*) FROM pois").fetchone()[0]
        finally:
            conn.close()
    except Exception:
        pois = []
        pois_count = 0

    try:
        veiculos = _VEICULOS_SERVICE.listar_veiculos()
    except Exception:
        veiculos = []

    return dict(
        regras_salvas=_get_regras_ativas(),
        pois_salvos=pois,
        pois_count=pois_count,
        veiculos_ativos=veiculos,
        usuario_atual=_usuario_atual(),
        ia_disponivel=_ia_disponivel(),
    )


def _normalize_column_name(name: str) -> str:
    name = str(name).strip().lower()
    name = unicodedata.normalize("NFKD", name)
    name = "".join(ch for ch in name if not unicodedata.combining(ch))
    name = name.replace(" ", "_").replace("/", "_").replace("-", "_")
    while "__" in name:
        name = name.replace("__", "_")
    return name


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [_normalize_column_name(col) for col in df.columns]
    return df


def _parse_number(value: Any, cast: type, error_message: str):
    if pd.isna(value):
        raise ValueError(error_message)

    if isinstance(value, str):
        normalized = value.strip().replace("\xa0", " ").replace("\u202f", " ").replace(" ", "")
        if not normalized or normalized.lower() in {"nan", "n/a", "na", "none", "null", "-", "--"}:
            raise ValueError(error_message)

        if "," in normalized:
            if "." in normalized and normalized.rfind(".") < normalized.rfind(","):
                normalized = normalized.replace(".", "")
            normalized = normalized.replace(",", ".")
        elif normalized.count(".") > 1:
            first_dot = normalized.find(".")
            normalized = normalized[:first_dot+1] + normalized[first_dot+1:].replace(".", "")

        value = normalized

    try:
        return cast(value)
    except Exception:
        raise ValueError(error_message)


def _resolver_coluna(df: pd.DataFrame, aliases: list[str]) -> str:
    columns = [_normalize_column_name(col) for col in df.columns]
    for alias in aliases:
        alias_norm = _normalize_column_name(alias)
        for i, col in enumerate(columns):
            if not col:
                continue
            if alias_norm == col or alias_norm in col or col in alias_norm:
                return df.columns[i]
    raise ValueError(f"Coluna não encontrada. Esperava uma das opções: {aliases}")


def _resolver_placa_coluna(df: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    aliases = [
        "Placa", "placa", "plate", "Identificador", "identificador",
        "Identificacao", "identificacao", "Vehicle", "vehicle", "veiculo", "id_veiculo",
        "Prefixo", "prefixo",
    ]
    for alias in aliases:
        try:
            column = _resolver_coluna(df, [alias])
        except ValueError:
            continue
        values = df[column]
        preenchidos = values.notna() & values.astype(str).str.strip().str.lower().ne("")
        preenchidos &= ~values.astype(str).str.strip().str.lower().isin({"nan", "none", "null"})
        if preenchidos.any():
            return df, column

    for column in df.columns:
        normalized = _normalize_column_name(column)
        if any(token in normalized for token in ("prefixo", "identificador", "identificacao", "veiculo", "vehicle")):
            values = df[column]
            preenchidos = values.notna() & values.astype(str).str.strip().str.lower().ne("")
            preenchidos &= ~values.astype(str).str.strip().str.lower().isin({"nan", "none", "null"})
            if preenchidos.any():
                return df, str(column)

    df = df.copy()
    df["_placa_sintetica"] = "VEICULO_UNICO"
    return df, "_placa_sintetica"


def _metadados_sidebar(
    df: pd.DataFrame,
    placa_col: str,
    cache_key: str | None = None,
) -> tuple[dict[str, str], str]:
    if cache_key:
        with _CACHE_LOCK:
            cached = _SIDEBAR_METADATA_CACHE.get(cache_key)
            if cached is not None:
                _SIDEBAR_METADATA_CACHE.move_to_end(cache_key)
                return cached[0].copy(), cached[1]

    colunas_normalizadas = {_normalize_column_name(str(coluna)): coluna for coluna in df.columns}
    nomes_motorista = {}
    coluna_motorista = next(
        (
            colunas_normalizadas[nome]
            for nome in ("motorista", "nome_motorista", "nome_do_motorista", "condutor", "nome_condutor", "driver")
            if nome in colunas_normalizadas
        ),
        None,
    )
    if coluna_motorista is not None:
        pares = df[[placa_col, coluna_motorista]].dropna().copy()
        pares[placa_col] = pares[placa_col].astype(str).str.strip()
        pares[coluna_motorista] = pares[coluna_motorista].astype(str).str.strip()
        pares = pares[
            pares[placa_col].ne("")
            & pares[coluna_motorista].ne("")
            & ~pares[coluna_motorista].str.lower().isin({"nan", "none", "null"})
        ].drop_duplicates(subset=[placa_col])
        nomes_motorista = dict(zip(pares[placa_col], pares[coluna_motorista]))

    coluna_data = next(
        (
            colunas_normalizadas[nome]
            for nome in ("timestamp", "data_hora", "data_e_hora", "datetime", "date_time", "horario", "data")
            if nome in colunas_normalizadas
        ),
        None,
    )
    data_arquivo = ""
    if coluna_data is not None:
        valores_data = df[coluna_data]
        if _normalize_column_name(str(coluna_data)) in {"data", "date"}:
            coluna_hora = next(
                (colunas_normalizadas[nome] for nome in ("hora", "horario", "time") if nome in colunas_normalizadas),
                None,
            )
            if coluna_hora is not None:
                valores_data = valores_data.astype(str) + " " + df[coluna_hora].astype(str)
        if pd.api.types.is_datetime64_any_dtype(valores_data):
            datas = valores_data.dropna()
        else:
            texto_data = valores_data.astype("string").str.strip()
            somente_datas = texto_data.str.extract(
                r"^(\d{1,4}[-/]\d{1,2}[-/]\d{1,4})",
                expand=False,
            ).dropna().drop_duplicates()
            valores_para_parsear = somente_datas if not somente_datas.empty else valores_data
            datas = pd.to_datetime(
                valores_para_parsear,
                dayfirst=True,
                format="mixed",
                errors="coerce",
            ).dropna()
        if not datas.empty:
            data_inicio = datas.min().strftime("%d/%m/%Y")
            data_fim = datas.max().strftime("%d/%m/%Y")
            data_arquivo = data_inicio if data_inicio == data_fim else f"{data_inicio}–{data_fim}"

    if cache_key:
        with _CACHE_LOCK:
            _SIDEBAR_METADATA_CACHE[cache_key] = (nomes_motorista.copy(), data_arquivo)
            _SIDEBAR_METADATA_CACHE.move_to_end(cache_key)
            while len(_SIDEBAR_METADATA_CACHE) > 64:
                _SIDEBAR_METADATA_CACHE.popitem(last=False)

    return nomes_motorista, data_arquivo


def ler_pois(texto: str) -> list[dict[str, object]]:
    pois = []
    for linha in texto.splitlines():
        if not linha.strip():
            continue
        partes = linha.strip().split(":")
        if len(partes) != 7:
            continue
        nome, tipo, lat, lon, raio, tempo, velocidade = partes
        pois.append(
            {
                "nome": nome,
                "tipo": tipo,
                "latitude": _parse_number(lat, float, "Latitude ou longitude inválida no arquivo de POIs."),
                "longitude": _parse_number(lon, float, "Latitude ou longitude inválida no arquivo de POIs."),
                "raio_metros": _parse_number(raio, float, "Raio inválido no arquivo de POIs."),
                "tempo_parado_seg": _parse_number(tempo, int, "Tempo parado inválido no arquivo de POIs."),
                "velocidade_maxima_kmh": _parse_number(velocidade, float, "Velocidade máxima inválida no arquivo de POIs."),
            }
        )
    return pois


def _ajustar_pois_tolerancia(
    pois: list[dict[str, object]],
    raio_tolerancia_m: float,
) -> list[dict[str, object]]:
    ajustados = []
    for poi in pois:
        copia = dict(poi)
        valor_raio = copia.get("raio_metros")
        try:
            raio_original = float(str(valor_raio).replace(",", ".")) if valor_raio is not None else 200.0
        except (ValueError, TypeError):
            raio_original = 200.0
        copia["raio_metros"] = max(raio_original, float(raio_tolerancia_m))
        ajustados.append(copia)
    return ajustados


def _save_uploaded_file(uploaded_file) -> str:
    dados = uploaded_file.read()
    digest = _measure("file_hash", lambda: hashlib.sha256(dados).hexdigest())
    _, extensao = os.path.splitext(uploaded_file.filename)
    extensao = extensao.lower() if extensao else ".csv"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=extensao)
    tmp.write(dados)
    tmp.flush()
    tmp.close()
    stat = os.stat(tmp.name)
    with _CACHE_LOCK:
        _FILE_HASH_CACHE[tmp.name] = (stat.st_size, stat.st_mtime_ns, stat.st_ino, digest)
        _FILE_HASH_CACHE.move_to_end(tmp.name)
        while len(_FILE_HASH_CACHE) > 64:
            _FILE_HASH_CACHE.popitem(last=False)
    return tmp.name


def _adicionar_regra(descricao: str, categoria: str = "GERAL", poi_id: str | None = None) -> str:
    regra_id = uuid.uuid4().hex
    conn = _get_db_connection()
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
        _invalidar_cache_regras()


@app.route("/excluir_regras", methods=["POST"])
@_login_required
def excluir_regras():
    regra_ids = request.form.getlist("regra_ids")
    if not regra_ids:
        flash("Nenhuma regra selecionada para exclusão.", "warning")
        return redirect(url_for("configuracoes"))

    conn = _get_db_connection()
    try:
        placeholders = ",".join("?" for _ in regra_ids)
        conn.execute(f"DELETE FROM regras_refinamento WHERE id IN ({placeholders})", tuple(regra_ids))
        conn.commit()
        flash(f"{len(regra_ids)} regra(s) excluída(s) com sucesso!", "success")
    except Exception as e:
        flash(f"Erro ao excluir regras: {e}", "danger")
    finally:
        conn.close()
        _invalidar_cache_regras()
    return redirect(url_for("configuracoes"))


@app.route("/excluir_pois", methods=["POST"])
@_login_required
def excluir_pois():
    poi_ids = request.form.getlist("poi_ids")
    if not poi_ids:
        flash("Nenhum POI selecionado para exclusão.", "warning")
        return redirect(url_for("configuracoes"))

    conn = _get_db_connection()
    try:
        placeholders = ",".join("?" for _ in poi_ids)
        conn.execute(f"DELETE FROM pois WHERE id IN ({placeholders})", tuple(poi_ids))
        conn.commit()
        flash(f"{len(poi_ids)} POI(s) excluído(s) com sucesso!", "success")
    except Exception as e:
        flash(f"Erro ao excluir POIs: {e}", "danger")
    finally:
        conn.close()
        _invalidar_cache_pois()
    return redirect(url_for("configuracoes"))


@app.route("/api/pois")
def api_pois():
    if _usuario_atual() is None:
        return _resposta_json_nao_autorizada()
    termo = request.args.get("q", "").strip()
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    limit = 50
    offset = (page - 1) * limit
    where = "WHERE nome LIKE ? COLLATE NOCASE" if termo else ""
    parametros = (f"%{termo}%",) if termo else ()
    conn = _get_db_connection()
    try:
        count_total = conn.execute("SELECT COUNT(*) FROM pois").fetchone()[0]
        total = conn.execute(f"SELECT COUNT(*) FROM pois {where}", parametros).fetchone()[0]
        rows = conn.execute(
            f"SELECT id, nome, raio_metros, latitude, longitude FROM pois {where} "
            "ORDER BY nome COLLATE NOCASE LIMIT ? OFFSET ?",
            (*parametros, limit, offset),
        ).fetchall()
    finally:
        conn.close()
    return jsonify({
        "items": [dict(row) for row in rows],
        "total": total,
        "count": count_total,
        "page": page,
        "pages": max(1, math.ceil(total / limit)),
    })


def _create_poi_id() -> str:
    return uuid.uuid4().hex


def _get_saved_pois() -> list[dict[str, object]]:
    """Retorna os POIs salvos, usando um cache em memória. Com uma base de 16k+
    POIs, evitar reabrir o SQLite e re-serializar as linhas em toda requisição
    (rota `/` GET/POST + context_processor) é o ganho de performance mais direto."""
    global _POIS_CACHE, _POIS_CACHE_REVISION
    with _CACHE_LOCK:
        if _POIS_CACHE is not None:
            return list(_POIS_CACHE)

    conn = _get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM pois ORDER BY nome COLLATE NOCASE").fetchall()
        pois = [dict(row) for row in rows]
    finally:
        conn.close()

    with _CACHE_LOCK:
        if _POIS_CACHE is None:
            _POIS_CACHE = pois
            _POIS_CACHE_REVISION += 1
        return list(_POIS_CACHE)


def _get_rastreamento_analyzer(
    pois: list[dict[str, object]],
    raio_tolerancia_m: float = 200.0,
) -> RastreamentoAnalyzer:
    campos_poi = (
        "nome",
        "tipo",
        "latitude",
        "longitude",
        "raio_metros",
        "tempo_parado_seg",
        "velocidade_maxima_kmh",
        "cidade",
        "estado",
        "rodovia",
        "address",
        "search_query",
    )
    with _CACHE_LOCK:
        revision = _POIS_CACHE_REVISION
        quantidade_salva = len(_POIS_CACHE or [])
    quantidade_personalizada = max(0, len(pois) - quantidade_salva)
    assinatura_personalizada = tuple(
        tuple(str(poi.get(campo, "")) for campo in campos_poi)
        for poi in pois[:quantidade_personalizada]
    )
    key = (revision, float(raio_tolerancia_m), assinatura_personalizada)
    with _CACHE_LOCK:
        analyzer = _ANALYZER_CACHE.get(key)
        if analyzer is not None:
            _ANALYZER_CACHE.move_to_end(key)
            return analyzer

    analyzer = _measure(
        "analyzer_initialization",
        RastreamentoAnalyzer,
        pois=pois,
        raio_tolerancia_m=raio_tolerancia_m,
    )
    with _CACHE_LOCK:
        existing = _ANALYZER_CACHE.get(key)
        if existing is not None:
            _ANALYZER_CACHE.move_to_end(key)
            return existing
        _ANALYZER_CACHE[key] = analyzer
        while len(_ANALYZER_CACHE) > 4:
            _ANALYZER_CACHE.popitem(last=False)
    return analyzer


def _get_saved_poi_names() -> set[str]:
    with _CACHE_LOCK:
        if _POIS_CACHE is not None:
            return {_normalize_column_name(str(poi["nome"])) for poi in _POIS_CACHE if poi.get("nome")}
    conn = _get_db_connection()
    try:
        rows = conn.execute("SELECT nome FROM pois").fetchall()
    finally:
        conn.close()
    return {_normalize_column_name(str(row["nome"])) for row in rows if row["nome"]}


def _save_saved_pois(pois: list[dict[str, object]]) -> None:
    conn = _get_db_connection()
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
    _invalidar_cache_pois()


def _converter_coordenada(val: Any) -> float | None:
    """Converte coordenadas em formato brasileiro (ex: -19.839.907 ou -19,839907)
    para float, removendo pontos extras de milhar antes da conversão."""
    if val is None or pd.isna(val):
        return None
    texto = str(val).strip().replace("\xa0", "").replace("\u202f", "").replace(" ", "")
    if not texto:
        return None
    if texto.count(".") > 1:
        # Múltiplos pontos: mantém o primeiro como separador decimal e remove os demais.
        partes = texto.split(".")
        texto = partes[0] + "." + "".join(partes[1:])
    elif "," in texto and "." in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif "," in texto:
        texto = texto.replace(",", ".")
    try:
        return float(texto)
    except ValueError:
        return None


def _converter_numero_opcional(val: Any, cast: type, default: float | int) -> Any:
    """Converte um valor numérico opcional (raio, tempo, velocidade) usando a mesma
    lógica de normalização de pontos/vírgulas. Retorna o default se vazio ou inválido."""
    if val is None or pd.isna(val):
        return default
    convertido = _converter_coordenada(val)
    if convertido is None:
        return default
    try:
        return cast(convertido)
    except (ValueError, TypeError):
        return default


def _parse_poi_dataframe(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df.empty:
        raise ValueError("Arquivo de POIs vazio.")

    # Limpa os nomes das colunas (remove espaços, acentos, caixa e caracteres especiais)
    # para tornar a detecção de colunas resiliente a variações da planilha (ex: " Latitude").
    working = _normalize_columns(df.copy())

    def _find_col(keywords: list[str]) -> str | None:
        return next((c for c in working.columns if any(k in c for k in keywords)), None)

    col_nome = _find_col(["local", "nome", "descricao", "poi", "localizacao"])
    col_lat = _find_col(["latitude", "lat"])
    col_lon = _find_col(["longitude", "longitud", "lon", "lng"])
    col_tipo = _find_col(["tipo", "categoria"])
    col_raio = _find_col(["raio"])
    col_tempo = _find_col(["tempo_parado", "tempo"])
    col_velocidade = _find_col(["velocidade_maxima", "velocidade"])
    col_cidade = _find_col(["cidade"])
    col_estado = _find_col(["estado", "uf"])
    col_rodovia = _find_col(["rodovia"])

    if not col_lat or not col_lon:
        raise ValueError(f"Colunas de Latitude e Longitude não encontradas. Colunas lidas: {list(df.columns)}")

    n = len(working)

    def _text_col(col: str | None, default: str) -> pd.Series:
        if not col:
            return pd.Series([default] * n, index=working.index)
        serie = working[col].astype(str).str.strip()
        return serie.where(working[col].notna() & (serie != ""), default)

    def _num_col(col: str | None, cast: type, default: float | int) -> pd.Series:
        if not col:
            return pd.Series([default] * n, index=working.index)
        # .map() opera célula a célula (mesma lógica de _converter_numero_opcional),
        # mas evita a reconstrução de uma Series por linha que .iterrows() faz,
        # sendo significativamente mais rápido em planilhas com milhares de POIs.
        return working[col].map(lambda v: _converter_numero_opcional(v, cast, default))

    nomes = _text_col(col_nome, "POI sem nome")
    tipos = _text_col(col_tipo, "Geral")
    cidades = _text_col(col_cidade, "")
    estados = _text_col(col_estado, "")
    rodovias = _text_col(col_rodovia, "")

    latitudes = working[col_lat].map(_converter_coordenada)
    longitudes = working[col_lon].map(_converter_coordenada)
    raios = _num_col(col_raio, float, 200.0)
    tempos = _num_col(col_tempo, int, 120)
    velocidades = _num_col(col_velocidade, float, 10.0)

    resultado = pd.DataFrame({
        "nome": nomes,
        "tipo": tipos,
        "latitude": latitudes,
        "longitude": longitudes,
        "cidade": cidades,
        "estado": estados,
        "rodovia": rodovias,
        "raio_metros": raios,
        "tempo_parado_seg": tempos,
        "velocidade_maxima_kmh": velocidades,
    })

    # Descarta linhas sem coordenadas válidas (mesmo critério do loop original).
    resultado = resultado.dropna(subset=["latitude", "longitude"])

    pois = resultado.to_dict("records")
    for poi in pois:
        poi["id"] = _create_poi_id()

    return pois # type: ignore


def _hash_file(caminho: str) -> str:
    with open(caminho, "rb") as arquivo:
        hasher = hashlib.sha256()
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            hasher.update(bloco)
    return hasher.hexdigest()


def _obter_hash_arquivo(caminho: str) -> str:
    stat = os.stat(caminho)
    identidade = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    with _CACHE_LOCK:
        cache = _FILE_HASH_CACHE.get(caminho)
        if cache and cache[:3] == identidade:
            _FILE_HASH_CACHE.move_to_end(caminho)
            return cache[3]
    digest = _measure("file_hash", _hash_file, caminho)
    with _CACHE_LOCK:
        _FILE_HASH_CACHE[caminho] = (*identidade, digest)
        _FILE_HASH_CACHE.move_to_end(caminho)
        while len(_FILE_HASH_CACHE) > 64:
            _FILE_HASH_CACHE.popitem(last=False)
    return digest


def _carregar_arquivo_cacheado(caminho: str) -> pd.DataFrame:
    global _DATAFRAME_CACHE_BYTES
    stat = os.stat(caminho)
    identidade = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
    with _CACHE_LOCK:
        hash_cache = _FILE_HASH_CACHE.get(caminho)
        digest = hash_cache[3] if hash_cache and hash_cache[:3] == identidade else None
        if digest:
            _FILE_HASH_CACHE.move_to_end(caminho)
    if digest is None:
        digest = _measure("file_hash", _hash_file, caminho)
        with _CACHE_LOCK:
            _FILE_HASH_CACHE[caminho] = (*identidade, digest)
            _FILE_HASH_CACHE.move_to_end(caminho)
            while len(_FILE_HASH_CACHE) > 64:
                _FILE_HASH_CACHE.popitem(last=False)
    with _CACHE_LOCK:
        cached = _DATAFRAME_CACHE.get(digest)
        if cached is not None:
            _DATAFRAME_CACHE.move_to_end(digest)
    if cached is not None:
        dataframe = _measure("dataframe_cache_copy", cached[0].copy, deep=True)
        app.logger.info("dataframe_cache result=hit hash=%s", digest[:12])
        return dataframe

    dataframe = carregar_arquivo(caminho)
    tamanho = int(dataframe.memory_usage(index=True, deep=True).sum())
    if tamanho <= _DATAFRAME_CACHE_MAX_BYTES:
        with _CACHE_LOCK:
            anterior = _DATAFRAME_CACHE.pop(digest, None)
            if anterior:
                _DATAFRAME_CACHE_BYTES -= anterior[1]
            _DATAFRAME_CACHE[digest] = (dataframe, tamanho)
            _DATAFRAME_CACHE_BYTES += tamanho
            while _DATAFRAME_CACHE_BYTES > _DATAFRAME_CACHE_MAX_BYTES and _DATAFRAME_CACHE:
                _, (_, tamanho_removido) = _DATAFRAME_CACHE.popitem(last=False)
                _DATAFRAME_CACHE_BYTES -= tamanho_removido
    app.logger.info("dataframe_cache result=miss hash=%s bytes=%d", digest[:12], tamanho)
    return dataframe.copy(deep=True)


def _cleanup_cached_file() -> None:
    file_path = session.pop("uploaded_file_path", None)
    session.pop("uploaded_file_name", None)
    if file_path and os.path.exists(file_path):
        try:
            os.unlink(file_path)
        except OSError:
            pass


def _format_duration(seconds: int) -> str:
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    minutes = minutes % 60
    return f"{hours}h {minutes}m" if minutes else f"{hours}h"


def _parse_velocidade_series(series: pd.Series) -> pd.Series:
    extraida = series.astype(str).str.extract(r"(-?\d+(?:[.,]\d+)?)")[0]
    return pd.to_numeric(extraida.str.replace(",", ".", regex=False), errors="coerce")


def _haversine_metros(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    return r * (2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a)))


def _find_missing_poi_rows(
    df: pd.DataFrame, 
    raio_tolerancia_m: float = 200.0, 
    nomes_pois_registrados: set[str] | None = None,
    pois_lista: list[dict[str, object]] | None = None
) -> tuple[list[dict[str, object]], list[str]]:
    try:
        timestamp_col = _resolver_coluna(df, ["timestamp", "data_hora", "datetime", "date_time", "horario", "data"])
        speed_col = _resolver_coluna(df, ["velocidade_kmh", "speed_kmh", "velocidade", "speed"])
    except ValueError:
        return [], []

    lat_col = None
    lon_col = None
    for alias in ["latitude", "lat"]:
        try:
            lat_col = _resolver_coluna(df, [alias])
            break
        except ValueError:
            continue

    for alias in ["longitude", "lon", "lng"]:
        try:
            lon_col = _resolver_coluna(df, [alias])
            break
        except ValueError:
            continue

    working = _normalize_columns(df.copy())
    working[timestamp_col] = pd.to_datetime(working[timestamp_col], dayfirst=True, format="mixed", errors="coerce")
    working[speed_col] = _parse_velocidade_series(working[speed_col]).fillna(9999)

    parados = working[working[speed_col] <= 10].dropna(subset=[timestamp_col]).copy()
    if parados.empty:
        return [], []

    if pois_lista and lat_col and lon_col and not parados.empty:
        lats_p = pd.to_numeric(parados[lat_col].astype(str).str.replace(",", "."), errors="coerce").values
        lons_p = pd.to_numeric(parados[lon_col].astype(str).str.replace(",", "."), errors="coerce").values

        poi_coords = []
        poi_raios = []
        for p in pois_lista:
            try:
                plat = float(str(p.get("latitude")).replace(",", "."))
                plon = float(str(p.get("longitude")).replace(",", "."))
                praio = float(str(p.get("raio_metros", 200.0)).replace(",", "."))
                poi_coords.append((plat, plon))
                poi_raios.append(max(praio, float(raio_tolerancia_m)))
            except (ValueError, TypeError):
                continue

        if poi_coords:
            poi_arr = np.radians(np.array(poi_coords))
            raios_arr = np.array(poi_raios)

            rad_lats = np.radians(lats_p)[:, None]
            rad_lons = np.radians(lons_p)[:, None]
            poi_lats = poi_arr[:, 0][None, :]
            poi_lons = poi_arr[:, 1][None, :]

            dlat = poi_lats - rad_lats
            dlon = poi_lons - rad_lons
            a = np.sin(dlat / 2.0)**2 + np.cos(rad_lats) * np.cos(poi_lats) * np.sin(dlon / 2.0)**2
            c = 2.0 * np.arctan2(np.sqrt(a), np.sqrt(1.0 - a))
            dist_metros = 6371000.0 * c

            is_longe = ~np.any(dist_metros <= raios_arr[None, :], axis=1)
            missing = parados[is_longe].copy()
        else:
            missing = parados.copy()
    else:
        poi_col = None
        for alias in ["poi", "local", "location", "ponto_de_interesse"]:
            try:
                poi_col = _resolver_coluna(df, [alias])
                break
            except ValueError:
                continue

        if poi_col:
            sem_poi = parados[poi_col].isna() | parados[poi_col].astype(str).str.strip().eq("")
            missing = parados[sem_poi].copy()
        else:
            missing = parados.copy()

    missing = missing.sort_values(timestamp_col).reset_index(drop=True)
    if missing.empty:
        return [], []

    groups: list[dict[str, object]] = []
    current_start = None
    current_end = None
    current_count = 0

    for timestamp in missing[timestamp_col].tolist():
        if current_start is None:
            current_start = timestamp
            current_end = timestamp
            current_count = 1
            continue

        if timestamp - current_end <= pd.Timedelta(minutes=10):
            current_end = timestamp
            current_count += 1
        else:
            if (current_end - current_start).total_seconds() >= 600:
                groups.append(
                    {
                        "Início": current_start,
                        "Fim": current_end,
                        "Duração": _format_duration(int((current_end - current_start).total_seconds())),
                        "Registros": current_count,
                    }
                )
            current_start = timestamp
            current_end = timestamp
            current_count = 1

    if current_start is not None and current_end is not None and (current_end - current_start).total_seconds() >= 600:
        groups.append(
            {
                "Início": current_start,
                "Fim": current_end,
                "Duração": _format_duration(int((current_end - current_start).total_seconds())),
                "Registros": current_count,
            }
        )

    if not groups:
        return [], []

    columns = ["Início", "Fim", "Duração", "Registros"]
    rows = [{str(key): value for key, value in record.items()} for record in groups]
    return rows, columns


def _find_suspicious_stops(
    df: pd.DataFrame, 
    raio_tolerancia_m: float = 200.0, 
    nomes_pois_registrados: set[str] | None = None,
    pois_lista: list[dict[str, object]] | None = None
) -> list[dict[str, object]]:
    try:
        _, placa_col = _resolver_placa_coluna(df)
    except ValueError:
        return []

    resultados: list[dict[str, object]] = []
    # Calcula a coluna de placa como string uma única vez e usa groupby para obter
    # os subsets por placa, evitando refazer `df[placa_col].astype(str) == placa`
    # (custo O(n_placas * n_linhas)) a cada iteração — importante em planilhas
    # grandes com muitas placas distintas.
    placas_str = df[placa_col].astype(str)
    for placa, subset in df.groupby(placas_str, sort=True):
        if not placa or placa == "nan":
            continue
        rows, _ = _find_missing_poi_rows(subset, raio_tolerancia_m, nomes_pois_registrados, pois_lista)
        for row in rows:
            resultados.append(
                {
                    "Placa": placa,
                    "Início": row["Início"],
                    "Fim": row["Fim"],
                    "Duração": row["Duração"],
                    "Registros": row["Registros"],
                }
            )

    resultados.sort(key=lambda item: str(item.get("Início", "")))
    return resultados


def _formatar_paradas_suspeitas(placa: str, rows: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {
            "Placa": placa,
            "Início": row["Início"],
            "Fim": row["Fim"],
            "Duração": row["Duração"],
            "Registros": row["Registros"],
        }
        for row in rows
    ]


def _gerar_timeline_viagem(
    df: pd.DataFrame,
    placa: str,
    pois: list[dict[str, object]],
    limite_velocidade_kmh: float,
    raio_tolerancia_m: float = 200.0,
    missing_rows: list[dict[str, object]] | None = None,
) -> list[dict[str, object]]:
    try:
        _, placa_col = _resolver_placa_coluna(df)
    except ValueError:
        return []

    subset = df[df[placa_col].astype(str) == placa]
    if subset.empty:
        return []

    analyzer = _get_rastreamento_analyzer(pois, raio_tolerancia_m)
    eventos = list(analyzer.gerar_eventos_viagem(subset, limite_velocidade_kmh))

    nomes_pois_registrados = {_normalize_column_name(str(p["nome"])) for p in pois if p.get("nome")}
    if missing_rows is None:
        missing_rows, _ = _find_missing_poi_rows(
            subset,
            raio_tolerancia_m,
            nomes_pois_registrados,
            pois_lista=pois,
        )
    for row in missing_rows:
        eventos.append(
            {
                "tipo": "parada_suspeita",
                "local": None,
                "inicio": row["Início"],
                "fim": row["Fim"],
                "em_andamento": False,
            }
        )

    eventos.sort(key=lambda e: e["inicio"])
    return eventos


def _gerar_resumo_geral_placas(df: pd.DataFrame, pois: list[dict[str, object]], raio_tolerancia_m: float = 200.0) -> str:
    try:
        working = _normalize_columns(df.copy())
        _, placa_col = _resolver_placa_coluna(working)
    except ValueError:
        return "Não foi possível detectar a coluna de placa para gerar o resumo geral."

    placas_str = working[placa_col].astype(str)
    if placas_str.dropna().empty:
        return "Nenhuma placa encontrada no arquivo."

    analyzer = _get_rastreamento_analyzer(pois, raio_tolerancia_m)
    try:
        nome_col = _resolver_coluna(
            working,
            [
                "nome_supervisor",
                "supervisor",
                "nome_motorista",
                "motorista",
                "condutor",
                "responsavel",
                "colaborador",
                "nome",
            ],
        )
    except ValueError:
        nome_col = None
    lines: list[str] = []
    # groupby computa todos os subsets de placa em uma única passada vetorizada,
    # em vez de refazer o filtro booleano `df[placa_col].astype(str) == placa`
    # para cada placa (O(n_placas * n_linhas) no código anterior).
    for placa, subset in working.groupby(placas_str, sort=True):
        if not placa or placa == "nan" or subset.empty:
            continue

        report = _gerar_situacao_placa(analyzer, subset)
        report_body = report
        if report.startswith("Relatório de rastreamento"):
            report_body = report.split("\n\n", 1)[-1]

        report_body = report_body.strip()
        if not report_body:
            report_body = "Nenhum evento relevante detectado."

        nome = ""
        if nome_col:
            nomes = subset[nome_col].dropna().astype(str).str.strip()
            nomes = nomes[~nomes.str.lower().isin({"", "nan", "none", "null"})]
            if not nomes.empty:
                nome = nomes.iloc[0]

        lines.append(_formatar_linha_resumo(placa, report_body, nome))

    resumo_bruto = "\n\n".join(lines)
    if agente_ia:
        regras_ativas = _get_regras_ativas()
        resumo_bruto = agente_ia.aplicar_regras_locais(resumo_bruto, regras_ativas)

    return _separar_resumo_por_placa(resumo_bruto, lines)


def _gerar_situacao_placa(analyzer: RastreamentoAnalyzer, df: pd.DataFrame) -> str:
    return analyzer.gerar_relatorio(df)


def _formatar_linha_resumo(placa: str, report_body: str, nome: str = "") -> str:
    """Formata paradas em residência no padrão operacional dos supervisores."""
    texto = " ".join(str(report_body).split())
    residencia_match = re.search(
        r"\bresid(?:e|ê)ncia(?:\s+(?:de|da|do))?\s+(.+?)(?=\s+(?:desde|às|as|em|na)\b|[.;]|$)",
        texto,
        flags=re.IGNORECASE,
    )
    nome_exibicao = nome.strip() or (residencia_match.group(1).strip(" .,:;") if residencia_match else "")
    prefixo = f"{placa} {nome_exibicao}".strip()
    if not residencia_match:
        return f"{prefixo}: {texto}"

    saida_match = re.search(
        r"\b(?:saiu|sa[ií]da)\b.*?\b(?:às|as)\s+(\d{1,2}:\d{2})",
        texto,
        flags=re.IGNORECASE,
    )
    if saida_match:
        return f"{prefixo}: Saída da residência as {saida_match.group(1)}."

    if re.search(r"\bestá\s+(?:em|na)\b", texto, flags=re.IGNORECASE):
        return f"{prefixo}: Está na residência."

    return f"{placa}: {texto}"


def _separar_resumo_por_placa(resumo: str, linhas_originais: list[str]) -> str:
    """Garante uma linha/parágrafo separado para cada placa após o refinamento."""
    if not resumo or len(linhas_originais) < 2:
        return resumo

    placas = [linha.split(":", 1)[0].strip() for linha in linhas_originais]
    for placa in placas[1:]:
        resumo = re.sub(rf"\s+(?={re.escape(placa)}\s*:)", "\n\n", resumo, count=1)
    return resumo


def _obter_posicoes_placas(df: pd.DataFrame) -> dict[str, tuple[float, float]]:
    """Retorna a última coordenada válida de cada placa para links de mapa."""
    try:
        working = _normalize_columns(df.copy())
        _, placa_col = _resolver_placa_coluna(working)
    except ValueError:
        return {}

    def _parece_placa_texto(texto: str) -> bool:
        texto_limpo = re.sub(r"[^A-Z0-9]", "", str(texto).upper())
        if not texto_limpo:
            return False
        return bool(re.fullmatch(r"[A-Z]{2,4}\d{2,5}[A-Z0-9]*", texto_limpo)) or bool(re.fullmatch(r"\d{2,5}[A-Z0-9]{2,5}", texto_limpo))

    def _extrair_par_coordenadas(valor: object) -> tuple[float | None, float | None]:
        texto = str(valor).strip()
        if not texto or texto.lower() in {"nan", "none", "null"}:
            return None, None
        if _parece_placa_texto(texto):
            return None, None

        pares = [
            re.search(r"[?&]q=(-?\d+(?:[.,]\d+)?),\s*(-?\d+(?:[.,]\d+)?)", texto, re.IGNORECASE),
            re.search(r"@(-?\d+(?:[.,]\d+)?),\s*(-?\d+(?:[.,]\d+)?)", texto, re.IGNORECASE),
        ]
        valores = next((match.groups() for match in pares if match), None)
        if valores is None:
            numeros = re.findall(r"-?\d+(?:[.,]\d+)?", texto)
            if len(numeros) < 2:
                return None, None
            valores = tuple(numeros[:2])

        latitude = _converter_coordenada(valores[0])
        longitude = _converter_coordenada(valores[1])
        if latitude is None or longitude is None or not (-90 <= latitude <= 90) or not (-180 <= longitude <= 180):
            return None, None
        return latitude, longitude

    lat_col = lon_col = None
    try:
        lat_col = _resolver_coluna(working, ["latitude", "lat"])
        lon_col = _resolver_coluna(working, ["longitude", "lon", "lng"])
    except ValueError:
        pass

    if lat_col and lon_col and lat_col != lon_col:
        working["_latitude_mapa"] = working[lat_col].map(_converter_coordenada)
        working["_longitude_mapa"] = working[lon_col].map(_converter_coordenada)
    else:
        coluna_combinada = None
        for aliases in (
            ["latitude_longitude", "latitude___longitude", "lat_lon", "coordenadas", "coordenada"],
            ["link_google", "google_maps", "link_mapa"],
        ):
            try:
                coluna_combinada = _resolver_coluna(working, aliases)
                break
            except ValueError:
                continue

        if coluna_combinada is None:
            return {}

        pares = working[coluna_combinada].map(_extrair_par_coordenadas)
        working["_latitude_mapa"] = pares.map(lambda par: par[0] if isinstance(par, tuple) else None)
        working["_longitude_mapa"] = pares.map(lambda par: par[1] if isinstance(par, tuple) else None)

    working = working.dropna(subset=["_latitude_mapa", "_longitude_mapa"])
    if working.empty:
        return {}

    posicoes: dict[str, tuple[float, float]] = {}
    for placa, subset in working.groupby(placa_col, sort=False):
        placa_texto = str(placa).strip()
        if placa_texto and placa_texto.lower() != "nan":
            ultima = subset.iloc[-1]
            posicoes[placa_texto] = (float(ultima["_latitude_mapa"]), float(ultima["_longitude_mapa"]))
    return posicoes


def _create_word_bytes(summary: str) -> bytes:
    if Document is None:
        raise RuntimeError("python-docx não está instalado. Instale com 'pip install python-docx'.")

    document = Document()
    document.add_heading("Resumo Geral de Placas", level=1)
    document.add_paragraph("Análise Inteligente de Frotas", style="Intense Quote")
    for line in summary.split("\n\n"):
        document.add_paragraph(line)

    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output.read()


@app.route("/download_word")
@_login_required
def download_word():
    resumo = session.get("word_summary")
    if not resumo:
        flash("Gere o resumo geral primeiro para poder baixar o Word.", "warning")
        return redirect("/")

    try:
        doc_bytes = _create_word_bytes(resumo)
    except RuntimeError as error:
        flash(str(error), "danger")
        return redirect("/")

    return send_file(
        BytesIO(doc_bytes),
        as_attachment=True,
        download_name="resumo_geral_frotas.docx",
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@app.route("/configuracoes", methods=["GET", "POST"])
@_login_required
def configuracoes():
    usuario = _usuario_atual()
    if request.method == "POST":
        if not usuario or not usuario["pode_cadastrar_usuarios"]:
            flash("Você não tem permissão para gerenciar usuários.", "warning")
            return redirect(url_for("configuracoes"))

        acao = request.form.get("acao")
        if acao == "criar_usuario":
            nome = request.form.get("nome", "").strip()
            senha = request.form.get("senha", "")
            pode_cadastrar = 1 if request.form.get("pode_cadastrar_usuarios") == "1" else 0
            if not nome or not senha:
                flash("Informe nome e senha para cadastrar o usuário.", "warning")
            else:
                conn = _get_db_connection()
                try:
                    conn.execute(
                        "INSERT INTO usuarios (id, nome, senha_hash, pode_cadastrar_usuarios) VALUES (?, ?, ?, ?)",
                        (uuid.uuid4().hex, nome, generate_password_hash(senha), pode_cadastrar),
                    )
                    conn.commit()
                    flash(f"Usuário {nome} cadastrado com sucesso.", "success")
                except sqlite3.IntegrityError:
                    flash("Já existe um usuário com esse nome.", "warning")
                finally:
                    conn.close()
        elif acao == "alternar_permissao":
            usuario_id = request.form.get("usuario_id", "")
            if usuario_id == usuario["id"]:
                flash("A permissão do seu próprio perfil não pode ser removida.", "warning")
            else:
                conn = _get_db_connection()
                try:
                    conn.execute(
                        "UPDATE usuarios SET pode_cadastrar_usuarios = CASE pode_cadastrar_usuarios WHEN 1 THEN 0 ELSE 1 END WHERE id = ?",
                        (usuario_id,),
                    )
                    conn.commit()
                    flash("Permissão de cadastro atualizada.", "success")
                finally:
                    conn.close()
        return redirect(url_for("configuracoes"))

    conn = _get_db_connection()
    try:
        usuarios = [dict(row) for row in conn.execute(
            "SELECT id, nome, pode_cadastrar_usuarios, ativo FROM usuarios ORDER BY nome COLLATE NOCASE"
        ).fetchall()]
    finally:
        conn.close()
    return _render_page("configuracoes.html", usuarios=usuarios)


def _extrair_header_robusto(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    tokens = ["prefixo", "placa", "identificador", "latitude", "longitude", "lat", "lon", "data", "hora", "timestamp", "velocidade", "speed"]
    for idx, row in df.head(20).iterrows():
        row_text = " ".join(str(cell).strip().lower() for cell in row.fillna("").tolist())
        matches = {token for token in tokens if token in row_text}
        if len(matches) < 2:
            continue
        header_df = df.iloc[idx:].copy()
        header_df.columns = header_df.iloc[0].fillna("").astype(str)
        return header_df.iloc[1:].reset_index(drop=True)

    return df


def _ler_csv_otimizado(source, sample: bytes) -> pd.DataFrame:
    separador = ";"
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            amostra_texto = sample.decode(encoding)
        except UnicodeDecodeError:
            continue
        try:
            separador = csv.Sniffer().sniff(amostra_texto[:65536], delimiters=",;\t|").delimiter
        except csv.Error:
            separadores = [",", ";", "\t", "|"]
            primeira_linha = next((linha for linha in amostra_texto.splitlines() if linha.strip()), "")
            separador = max(separadores, key=primeira_linha.count) if primeira_linha else ";"
        try:
            return _measure(
                "csv_parse",
                pd.read_csv,
                source,
                encoding=encoding,
                sep=separador,
                header=None,
                nrows=_MAX_DATA_ROWS + 2,
            )
        except (UnicodeDecodeError, pd.errors.ParserError, pd.errors.EmptyDataError, ValueError):
            continue
    raise ValueError(
        "Não foi possível ler o CSV. Verifique a codificação (UTF-8, cp1252 ou latin-1), "
        "o separador e se o arquivo contém uma linha de cabeçalho válida."
    )


def _normalizar_arquivo_lido(df: pd.DataFrame) -> pd.DataFrame:
    df = _measure("header", _extrair_header_robusto, df)
    if len(df) > _MAX_DATA_ROWS:
        raise ValueError(
            f"A planilha excede o limite de {_MAX_DATA_ROWS:,} registros. "
            "Divida o arquivo em partes menores; os registros não foram truncados."
        )
    return _measure("normalize", _normalize_columns, df)


def carregar_arquivo(uploaded_file) -> pd.DataFrame:
    if isinstance(uploaded_file, str):
        caminho = uploaded_file
        if not os.path.exists(caminho):
            raise FileNotFoundError(f"Arquivo não encontrado: {caminho}.")
        if os.path.getsize(caminho) > _MAX_UPLOAD_BYTES:
            raise ValueError("O arquivo excede o limite de 100 MB. Divida a planilha em partes menores.")

        extensao = os.path.splitext(caminho)[1].lower()
        if extensao == ".csv":
            with open(caminho, "rb") as arquivo:
                amostra = arquivo.read(65536)
            df = _ler_csv_otimizado(caminho, amostra)
            if len(df.columns) < 2:
                raise ValueError("O CSV deve ter mais de uma coluna. Verifique o separador do arquivo.")
            return _normalizar_arquivo_lido(df)

        if extensao in {".xls", ".xlsx"}:
            try:
                df = _measure("file_parse", pd.read_excel, caminho, engine="calamine", header=None, nrows=_MAX_DATA_ROWS + 2)
            except (ImportError, ValueError):
                df = _measure("file_parse", pd.read_excel, caminho, header=None, nrows=_MAX_DATA_ROWS + 2)
            return _normalizar_arquivo_lido(df)

        raise ValueError("Formato não suportado. Use CSV ou Excel.")

    nome = uploaded_file.filename
    if not nome:
        raise ValueError("Nenhum arquivo selecionado.")

    _, extensao = os.path.splitext(nome)
    extensao = extensao.lower()

    if extensao == ".csv":
        dados = uploaded_file.read()
        if len(dados) > _MAX_UPLOAD_BYTES:
            raise ValueError("O arquivo excede o limite de 100 MB. Divida a planilha em partes menores.")
        df = _ler_csv_otimizado(io.BytesIO(dados), dados[:65536])
        if len(df.columns) < 2:
            raise ValueError("O CSV deve ter mais de uma coluna. Verifique o separador do arquivo.")
        return _normalizar_arquivo_lido(df)

    if extensao in {".xls", ".xlsx"}:
        dados = uploaded_file.read()
        if len(dados) > _MAX_UPLOAD_BYTES:
            raise ValueError("O arquivo excede o limite de 100 MB. Divida a planilha em partes menores.")
        buffer = io.BytesIO(dados)
        try:
            df = _measure("file_parse", pd.read_excel, buffer, engine="calamine", header=None, nrows=_MAX_DATA_ROWS + 2)
        except (ImportError, ValueError):
            buffer.seek(0)
            df = _measure("file_parse", pd.read_excel, buffer, header=None, nrows=_MAX_DATA_ROWS + 2)
        return _normalizar_arquivo_lido(df)

    raise ValueError("Formato não suportado. Use CSV ou Excel.")


@app.route("/", methods=["GET", "POST"])
@_login_required
def index():
    report = None
    pois_text = (
        "ClienteA:cliente:-23.5505:-46.6333:300:120:10\n"
        "PostoX:posto:-23.5600:-46.6400:250:120:10"
    )
    placa_escolhida = request.form.get("placa", "")
    try:
        raio_suspeita = float(request.form.get("raio_suspeita", 200) or 200)
    except (TypeError, ValueError):
        raio_suspeita = 200.0

    action = request.form.get("action", "analyze")
    missing_rows: list[dict[str, object]] = []
    missing_columns: list[str] = []
    placas: list[str] = []
    resumo_geral = None
    report_refinement_context = ""
    summary_refinement_context = ""
    paradas_suspeitas: list[dict[str, object]] = []
    timeline_eventos: list[dict[str, object]] = []
    conducao_analysis: dict[str, Any] | None = None
    docx_available = Document is not None
    uploaded_file_path = session.get("uploaded_file_path")
    file_name = session.get("uploaded_file_name", "")
    motoristas_por_placa: dict[str, str] = {}
    data_arquivo = ""
    saved_pois = _get_saved_pois() if request.method == "POST" else []
    nomes_pois_registrados = (
        {_normalize_column_name(str(p["nome"])) for p in saved_pois if p.get("nome")}
        if saved_pois
        else _get_saved_poi_names()
    )

    if uploaded_file_path and not os.path.exists(uploaded_file_path):
        _cleanup_cached_file()
        uploaded_file_path = None
        file_name = ""

    # GET RÁPIDO
    if request.method == "GET" and uploaded_file_path and os.path.exists(uploaded_file_path):
        try:
            df_full = _carregar_arquivo_cacheado(uploaded_file_path)
            df_full, placa_col = _measure("vehicle_column_resolution", _resolver_placa_coluna, df_full)
            placas = sorted(df_full[placa_col].dropna().astype(str).unique().tolist())
            motoristas_por_placa, data_arquivo = _metadados_sidebar(
                df_full, placa_col, _obter_hash_arquivo(uploaded_file_path)
            )
            if not placa_escolhida and placas:
                placa_escolhida = placas[0]

            df_placa = df_full[df_full[placa_col].astype(str) == placa_escolhida] if placa_escolhida else df_full
            missing_rows, missing_columns = _measure("poi_detection", _find_missing_poi_rows, df_placa, raio_suspeita, nomes_pois_registrados)
            paradas_suspeitas = _find_suspicious_stops(df_placa, raio_suspeita, nomes_pois_registrados)
        except Exception as error:
            app.logger.exception("Falha ao carregar o arquivo da sessão")
            flash(f"Não foi possível carregar o arquivo da sessão: {error}", "danger")
            _cleanup_cached_file()
            uploaded_file_path = None
            file_name = ""

    # POST OTIMIZADO (CARREGAMENTO ÚNICO DO ARQUIVO)
    if request.method == "POST":
        arquivo = request.files.get("arquivo")
        arquivo_pois = request.files.get("arquivo_pois")
        pois_text = request.form.get("pois", "")

        action = request.form.get("action") or request.form.get("submit") or ""

        if action == "import_pois" or "import_pois" in request.form or (arquivo_pois and arquivo_pois.filename):
            if not arquivo_pois or not arquivo_pois.filename:
                flash("Selecione um arquivo CSV ou Excel de POIs para importar.", "warning")
            else:
                try:
                    df_pois = carregar_arquivo(arquivo_pois)
                    imported_pois = _parse_poi_dataframe(df_pois)
                    _save_saved_pois(imported_pois)
                    flash(f"{len(imported_pois)} POI(s) importado(s) com sucesso.", "success")
                except Exception as error:
                    flash(f"Erro ao processar POIs: {error}", "danger")
            return redirect(url_for("configuracoes"))

        if arquivo and arquivo.filename:
            try:
                new_path = _measure("upload_save", _save_uploaded_file, arquivo)
                if uploaded_file_path and uploaded_file_path != new_path and os.path.exists(uploaded_file_path):
                    try:
                        os.unlink(uploaded_file_path)
                    except OSError:
                        pass
                uploaded_file_path = new_path
                session["uploaded_file_path"] = new_path
                session["uploaded_file_name"] = arquivo.filename
                file_name = arquivo.filename
            except Exception as error:
                flash(str(error), "danger")

        if not uploaded_file_path or not os.path.exists(uploaded_file_path):
            flash("Selecione um arquivo CSV ou Excel para continuar.", "warning")
            return _render_page(
                "index.html",
                report=report,
                placa_escolhida=placa_escolhida,
                raio_suspeita=raio_suspeita,
                paradas_suspeitas=paradas_suspeitas,
                timeline_eventos=timeline_eventos,
                placas=placas,
                file_name=file_name,
                motoristas_por_placa=motoristas_por_placa,
                data_arquivo=data_arquivo,
                resumo_geral=resumo_geral,
                docx_available=docx_available,
                conducao_analysis=conducao_analysis,
            )

        # 1. Carrega o arquivo UMA ÚNICA VEZ em memória
        try:
            df_full = _carregar_arquivo_cacheado(uploaded_file_path)
            df_full, placa_col = _measure("vehicle_column_resolution", _resolver_placa_coluna, df_full)
            placas = sorted(df_full[placa_col].dropna().astype(str).unique().tolist())
            motoristas_por_placa, data_arquivo = _metadados_sidebar(
                df_full, placa_col, _obter_hash_arquivo(uploaded_file_path)
            )
            if not placa_escolhida and placas:
                placa_escolhida = placas[0]
        except Exception as error:
            flash(str(error), "danger")
            return _render_page(
                "index.html",
                report=report,
                placa_escolhida=placa_escolhida,
                raio_suspeita=raio_suspeita,
                paradas_suspeitas=paradas_suspeitas,
                timeline_eventos=timeline_eventos,
                placas=placas,
                file_name=file_name,
                motoristas_por_placa=motoristas_por_placa,
                data_arquivo=data_arquivo,
                resumo_geral=resumo_geral,
                docx_available=docx_available,
                conducao_analysis=conducao_analysis,
            )

        df_placa = _measure(
            "vehicle_filter",
            lambda: df_full[df_full[placa_col].astype(str) == placa_escolhida] if placa_escolhida else df_full,
        )

        # 2. Processa os POIs
        pois = ler_pois(pois_text) + [{k: v for k, v in p.items() if k != "id"} for p in saved_pois]
        pois_ajustados = _ajustar_pois_tolerancia(pois, raio_suspeita)

        limite_velocidade_kmh = 110.0
        # 3. Executa a Ação Solicitada
        try:
            missing_rows, _ = _measure("poi_detection", _find_missing_poi_rows,
                df_placa,
                raio_suspeita,
                nomes_pois_registrados,
                pois_lista=pois_ajustados,
            )
            if placa_escolhida:
                paradas_suspeitas = _formatar_paradas_suspeitas(placa_escolhida, missing_rows)

            if action == "summary":
                resumo_geral = _measure("summary_calculation", _gerar_resumo_geral_placas, df_full, pois_ajustados, raio_tolerancia_m=raio_suspeita)
                summary_refinement_context = f"{_obter_hash_arquivo(uploaded_file_path)}|summary|{raio_suspeita}"
                session["word_summary"] = resumo_geral
            elif action == "timeline":
                timeline_eventos = _measure("timeline_calculation", _gerar_timeline_viagem,
                    df_full,
                    placa_escolhida,
                    pois_ajustados,
                    limite_velocidade_kmh,
                    raio_suspeita,
                    missing_rows=missing_rows,
                )
            elif action == "driving":
                conducao_analysis = _measure("driving_calculation", analisar_conducao, df_placa)
                if len(placas) > 1:
                    conducao_analysis["comparativo_placas"] = _measure("plate_comparison", comparar_placas, df_full)
            else:
                analyzer = _get_rastreamento_analyzer(pois_ajustados, raio_suspeita)
                relatorio_bruto = _measure("report_calculation", _gerar_situacao_placa, analyzer, df_placa)
                regras_ativas = _get_regras_ativas()
                report = (
                    agente_ia.aplicar_regras_locais(relatorio_bruto, regras_ativas)
                    if agente_ia
                    else relatorio_bruto
                )
                report_refinement_context = (
                    f"{_obter_hash_arquivo(uploaded_file_path)}|{placa_escolhida}|{raio_suspeita}"
                )

        except Exception as error:
            flash(str(error), "danger")

        return _render_page(
            "index.html",
            report=report,
            placa_escolhida=placa_escolhida,
            raio_suspeita=raio_suspeita,
            paradas_suspeitas=paradas_suspeitas,
            timeline_eventos=timeline_eventos,
            placas=placas,
            file_name=file_name,
            motoristas_por_placa=motoristas_por_placa,
            data_arquivo=data_arquivo,
            resumo_geral=resumo_geral,
            docx_available=docx_available,
            conducao_analysis=conducao_analysis,
            report_refinement_context=report_refinement_context,
            summary_refinement_context=summary_refinement_context,
        )

    return _render_page(
        "index.html",
        report=report,
        placa_escolhida="",
        raio_suspeita=raio_suspeita,
        paradas_suspeitas=paradas_suspeitas,
        timeline_eventos=timeline_eventos,
        placas=[],
        file_name=file_name,
        motoristas_por_placa=motoristas_por_placa,
        data_arquivo=data_arquivo,
        resumo_geral=resumo_geral,
        docx_available=docx_available,
        conducao_analysis=conducao_analysis,
    )


@app.route("/api/conducao/chat", methods=["POST"])
def api_chat_conducao():
    if _usuario_atual() is None:
        return jsonify({
            "erro": "Sua sessão expirou. Entre novamente para continuar.",
            "login_url": url_for("login", proxima=request.path),
        }), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"erro": "Envie uma pergunta em formato JSON."}), 400

    pergunta = str(payload.get("pergunta", "")).strip()
    placa = str(payload.get("placa", "")).strip()
    if not pergunta or len(pergunta) > 500:
        return jsonify({"erro": "A pergunta deve ter entre 1 e 500 caracteres."}), 400

    uploaded_file_path = session.get("uploaded_file_path")
    if not uploaded_file_path or not os.path.exists(uploaded_file_path):
        return jsonify({"erro": "Carregue um arquivo de rastreamento antes de usar o chat."}), 409

    try:
        df = _carregar_arquivo_cacheado(uploaded_file_path)
        df, placa_col = _resolver_placa_coluna(df)
        placas = set(df[placa_col].dropna().astype(str))
        if not placa or placa not in placas:
            return jsonify({"erro": "Selecione um veículo presente no arquivo carregado."}), 400

        df_placa = df[df[placa_col].astype(str) == placa]
        metricas = analisar_conducao(df_placa)
    except (OSError, ValueError) as error:
        return jsonify({"erro": str(error)}), 422

    if agente_ia:
        resposta = agente_ia.responder_chat_conducao(pergunta, metricas)
    elif pergunta_relacionada(pergunta):
        resposta = responder_com_dados(pergunta, metricas)
    else:
        resposta = "Posso responder apenas sobre os dados de condução e telemática carregados neste aplicativo."
    return jsonify({"resposta": resposta})


def _resposta_json_nao_autorizada():
    return jsonify({
        "erro": "Sua sessão expirou. Entre novamente para continuar.",
        "login_url": url_for("login", proxima=request.path),
    }), 401


@app.route("/api/conducao/recomendacoes", methods=["POST"])
def api_recomendacoes_conducao():
    if _usuario_atual() is None:
        return _resposta_json_nao_autorizada()
    if request.content_length and request.content_length > 128 * 1024:
        return jsonify({"erro": "As métricas enviadas excedem o limite permitido."}), 413
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("metricas"), dict):
        return jsonify({"erro": "Envie as métricas agregadas da condução em formato JSON."}), 400
    metricas = payload["metricas"]
    if not _ia_disponivel():
        return jsonify({"erro": "IA desativada ou sem credenciais. As recomendações locais continuam disponíveis."}), 503
    try:
        agente_ia.reset_request_state()
        recomendacoes = _measure("ai_driving_recommendations", agente_ia.gerar_recomendacoes_conducao, metricas)
        if agente_ia.last_error:
            return jsonify({"erro": _mensagem_erro_ia("As recomendações locais continuam disponíveis.")}), 502
    except Exception:
        app.logger.exception("Falha ao gerar recomendações de condução com IA")
        return jsonify({"erro": "Não foi possível gerar recomendações com IA. As recomendações locais continuam disponíveis."}), 502
    return jsonify({"recomendacoes": recomendacoes})


@app.route("/api/timeline", methods=["POST"])
def api_timeline():
    if _usuario_atual() is None:
        return _resposta_json_nao_autorizada()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"erro": "Envie placa e tolerância em formato JSON."}), 400
    placa = str(payload.get("placa", "")).strip()
    try:
        raio = float(payload.get("raio_suspeita", 200))
    except (TypeError, ValueError):
        return jsonify({"erro": "A tolerância deve ser um número válido."}), 400
    caminho = session.get("uploaded_file_path")
    if not caminho or not os.path.exists(caminho):
        return jsonify({"erro": "Carregue um arquivo de rastreamento antes de abrir a timeline."}), 409
    try:
        df = _carregar_arquivo_cacheado(caminho)
        df, placa_col = _resolver_placa_coluna(df)
        placas = set(df[placa_col].dropna().astype(str))
        if not placa or placa not in placas:
            return jsonify({"erro": "A placa selecionada não existe no arquivo carregado."}), 400
        df_placa = df[df[placa_col].astype(str) == placa]
        pois = _ajustar_pois_tolerancia(_get_saved_pois(), raio)
        nomes_pois = {_normalize_column_name(str(poi["nome"])) for poi in pois if poi.get("nome")}
        missing_rows, _ = _measure("poi_detection", _find_missing_poi_rows, df_placa, raio, nomes_pois, pois)
        eventos = _measure(
            "timeline_calculation",
            _gerar_timeline_viagem,
            df,
            placa,
            pois,
            110.0,
            raio,
            missing_rows=missing_rows,
        )
    except (OSError, ValueError) as error:
        return jsonify({"erro": str(error)}), 422
    return jsonify({"eventos": eventos})


@app.route("/api/refinar_relatorio", methods=["POST"])
def api_refinar_relatorio():
    if _usuario_atual() is None:
        return _resposta_json_nao_autorizada()
    if request.content_length and request.content_length > 200_000:
        return jsonify({"erro": "O relatório excede o limite permitido."}), 413
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"erro": "Envie o relatório local em formato JSON."}), 400
    relatorio = str(payload.get("relatorio", ""))
    if not relatorio.strip() or len(relatorio) > 50_000:
        return jsonify({"erro": "O relatório deve conter até 50.000 caracteres."}), 400
    if not _ia_disponivel():
        return jsonify({"erro": "IA desativada ou sem credenciais. O relatório original continua disponível."}), 503
    cache_context = str(payload.get("context", ""))[:2_000]
    try:
        agente_ia.reset_request_state()
        refinado = _measure(
            "ai_refinement",
            agente_ia.refinar_relatorio,
            relatorio,
            _get_regras_ativas(),
            cache_context,
            bool(payload.get("force", False)),
        )
        if agente_ia.last_error:
            return jsonify({"erro": _mensagem_erro_ia()}), 502
    except Exception:
        app.logger.exception("Falha ao refinar relatório com IA")
        return jsonify({"erro": "Não foi possível refinar com IA. O relatório original continua disponível."}), 502
    return jsonify({"relatorio": refinado, "cached": agente_ia.last_cache_hit})


@app.route("/api/auditoria/resumo_ia", methods=["POST"])
def api_resumo_auditoria_ia():
    if _usuario_atual() is None:
        return _resposta_json_nao_autorizada()
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("estatisticas"), dict):
        return jsonify({"erro": "Envie as estatísticas agregadas da auditoria."}), 400
    if not _ia_disponivel():
        return jsonify({"erro": "IA desativada ou sem credenciais. A auditoria continua disponível."}), 503

    chaves = (
        "total_planejado",
        "total_executado",
        "total_nao_executado",
        "total_sem_geolocalizacao",
        "percentual_execucao",
    )
    estatisticas = {
        chave: payload["estatisticas"].get(chave)
        for chave in chaves
        if isinstance(payload["estatisticas"].get(chave), (int, float))
    }
    if not estatisticas:
        return jsonify({"erro": "As estatísticas agregadas da auditoria são inválidas."}), 400
    cache_context = str(payload.get("context", ""))[:2_000]

    try:
        agente_ia.reset_request_state()
        resumo = _measure(
            "ai_audit_summary",
            agente_ia.gerar_resumo_auditoria,
            estatisticas,
            cache_context,
            bool(payload.get("force", False)),
        )
        if not resumo or agente_ia.last_error:
            return jsonify({"erro": _mensagem_erro_ia("Os resultados da auditoria continuam disponíveis.")}), 502
    except Exception:
        app.logger.exception("Falha ao gerar resumo da auditoria com IA")
        return jsonify({"erro": "Não foi possível gerar o resumo com IA. Os resultados da auditoria continuam disponíveis."}), 502
    return jsonify({"resumo": resumo, "cached": agente_ia.last_cache_hit})


@app.route("/adicionar_regra_feedback", methods=["POST"])
@_login_required
def adicionar_regra_feedback():
    descricao = request.form.get("descricao_regra", "").strip()
    categoria = request.form.get("categoria", "GERAL").strip()
    poi_id = request.form.get("poi_id") or None

    if not descricao:
        flash("A descrição da regra não pode estar vazia.", "warning")
    else:
        _adicionar_regra(descricao, categoria, poi_id)
        flash("Instrução de IA salva com sucesso!", "success")

    return redirect(url_for("configuracoes"))


@app.route("/auditoria_roteiro", methods=["GET", "POST"])
@_login_required
def auditoria_roteiro_view():
    """Módulo de Auditoria de Roteiro: cruza a planilha de carregamento
    (romaneio) com o log de rastreio de uma placa específica, usando uma
    tolerância de distância configurável, para identificar entregas
    executadas vs. não executadas. O resumo opcional por IA é gerado apenas
    quando o usuário solicita explicitamente.
    """
    resultado_auditoria: dict[str, Any] | None = None
    placa_escolhida = request.form.get("placa_auditoria", "").strip()
    try:
        tolerancia_m = float(request.form.get("tolerancia_m", 50) or 50)
    except (TypeError, ValueError):
        tolerancia_m = 50.0

    placas_disponiveis: list[str] = []
    file_name_carregamento = session.get("auditoria_carregamento_nome", "")
    file_name_rastreio = session.get("auditoria_rastreio_nome", "")

    if request.method == "POST":
        arquivo_carregamento = request.files.get("arquivo_carregamento")
        arquivo_rastreio = request.files.get("arquivo_rastreio")

        caminho_carregamento = session.get("auditoria_carregamento_path")
        caminho_rastreio = session.get("auditoria_rastreio_path")

        try:
            if arquivo_carregamento and arquivo_carregamento.filename:
                caminho_carregamento = _save_uploaded_file(arquivo_carregamento)
                session["auditoria_carregamento_path"] = caminho_carregamento
                session["auditoria_carregamento_nome"] = arquivo_carregamento.filename
                file_name_carregamento = arquivo_carregamento.filename

            if arquivo_rastreio and arquivo_rastreio.filename:
                caminho_rastreio = _save_uploaded_file(arquivo_rastreio)
                session["auditoria_rastreio_path"] = caminho_rastreio
                session["auditoria_rastreio_nome"] = arquivo_rastreio.filename
                file_name_rastreio = arquivo_rastreio.filename
        except Exception as error:
            flash(f"Erro ao salvar arquivo enviado: {error}", "danger")
            caminho_carregamento = None
            caminho_rastreio = None

        if not caminho_carregamento or not os.path.exists(caminho_carregamento):
            flash("Envie a planilha de carregamento (romaneio) para continuar.", "warning")
        elif not caminho_rastreio or not os.path.exists(caminho_rastreio):
            flash("Envie o arquivo de logs de rastreio para continuar.", "warning")
        else:
            try:
                df_carregamento = _carregar_arquivo_cacheado(caminho_carregamento)
                df_rastreio = _carregar_arquivo_cacheado(caminho_rastreio)

                # Descobre as placas disponíveis na planilha de carregamento
                # para popular o seletor dinâmico da UI (dropdown).
                try:
                    carregamento_normalizado = auditoria_roteiro.normalize_columns(df_carregamento)
                    col_placa_disp = auditoria_roteiro._resolver_coluna_flex(
                        carregamento_normalizado, auditoria_roteiro._ALIASES_PLACA
                    )
                    if col_placa_disp:
                        placas_disponiveis = sorted(
                            carregamento_normalizado[col_placa_disp]
                            .dropna().astype(str).str.strip().str.upper().unique().tolist()
                        )
                except Exception:
                    placas_disponiveis = []

                pois_cadastrados = _get_saved_pois()
                resultado_auditoria = auditoria_roteiro.executar_auditoria(
                    df_carregamento, df_rastreio, placa_escolhida, pois_cadastrados, tolerancia_m
                )
            except Exception as error:
                flash(f"Erro ao executar a auditoria: {error}", "danger")

    return _render_page(
        "auditoria_roteiro.html",
        resultado_auditoria=resultado_auditoria,
        placa_escolhida=placa_escolhida,
        placas_disponiveis=placas_disponiveis,
        tolerancia_m=tolerancia_m,
        file_name_carregamento=file_name_carregamento,
        file_name_rastreio=file_name_rastreio,
    )

# ====== ROTA DE UPLOAD - NOVO SISTEMA (ADICIONE ISTO) ======

@app.route("/upload_rastreamento", methods=["POST"])
@_login_required
def upload_rastreamento():
    """
    Rota para upload de arquivos de rastreamento de qualquer fonte.
    Compatível com SS Telemática, Vivo, TIM, etc.
    """
    arquivo = request.files.get("arquivo")
    nome_fonte = request.form.get("nome_fonte", "GENERICA")
    
    if not arquivo:
        flash("Selecione um arquivo", "warning")
        return redirect("/")
    
    try:
        # 1. Salvar arquivo temporário
        caminho_temp = _save_uploaded_file(arquivo)
        
        # 2. Ler com novo sistema
        eventos, stats = ler_rastreamento(caminho_temp, nome_fonte)
        
        # 3. Converter para DataFrame (compatível com sistema antigo)
        df = AdaptadorParaRastreamento.eventos_para_dataframe(eventos)
        
        # 4. Guardar na sessão
        session["df_rastreamento"] = df.to_json()
        session["stats_rastreamento"] = stats
        session["fonte_rastreamento"] = nome_fonte
        
        # 5. Mostrar resultado
        flash(
            f"✅ {stats['eventos_validos']} eventos válidos de {nome_fonte}",
            "success"
        )
        
    except Exception as e:
        flash(f"❌ Erro: {str(e)}", "danger")
    finally:
        # Limpar arquivo temporário
        if os.path.exists(caminho_temp):
            os.unlink(caminho_temp)
    
    return redirect("/")

# ============================================================

def _registrar_dispositivo_recebido(payload: dict[str, Any]) -> dict[str, Any]:
    normalizado = normalizar_payload_dispositivo(payload)
    veiculo = _VEICULOS_SERVICE.registrar_ou_atualizar(payload)

    recentes = session.get("dispositivos_recentes", [])
    recentes.insert(0, {
        **normalizado,
        "veiculo_id": veiculo["veiculo_id"],
    })
    session["dispositivos_recentes"] = recentes[:20]
    session.modified = True
    return {
        **normalizado,
        "veiculo_id": veiculo["veiculo_id"],
        "ultima_posicao": veiculo["ultima_posicao"],
    }


@app.route("/api/dispositivos/receber", methods=["POST"])
def api_receber_dispositivo():
    try:
        payload = request.get_json(silent=True)
        if payload is None:
            payload = request.form.to_dict()
        if not payload:
            return {"ok": False, "erro": "Nenhum payload recebido."}, 400

        if not isinstance(payload, dict):
            return {"ok": False, "erro": "Payload deve ser um objeto JSON."}, 400

        normalizado = _registrar_dispositivo_recebido(payload)
        return {
            "ok": True,
            "mensagem": "Payload do dispositivo recebido e normalizado.",
            "dados": normalizado,
        }, 200
    except Exception as error:
        return {"ok": False, "erro": str(error)}, 400


@app.route("/api/dispositivos/recentes", methods=["GET"])
def api_dispositivos_recentes():
    recentes = session.get("dispositivos_recentes", [])
    return {"ok": True, "dados": recentes}, 200


@app.route("/api/veiculos", methods=["GET"])
def api_veiculos():
    return {"ok": True, "dados": _VEICULOS_SERVICE.listar_veiculos()}, 200


def _find_available_port(initial_port: int = 5000) -> int:
    port = initial_port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        while True:
            try:
                sock.bind(("0.0.0.0", port))
                return port
            except OSError:
                port += 1


def _is_port_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def _get_server_port(default_port: int = 5000) -> int:
    port_str = os.environ.get("PORT")
    if port_str:
        try:
            port = int(port_str)
        except ValueError:
            raise RuntimeError("Valor inválido para a variável de ambiente PORT. Use um número inteiro.")

        if _is_port_available(port):
            return port
        raise RuntimeError(f"Porta {port} já está em uso. Pare o serviço existente ou defina PORT com outra porta.")

    if _is_port_available(default_port):
        return default_port

    return _find_available_port(default_port + 1)


def _open_browser(port: int) -> None:
    url = f"http://127.0.0.1:{port}/"

    def _try_open() -> None:
        time.sleep(1.0)
        try:
            webbrowser.open_new_tab(url)
        except Exception:
            pass

    thread = threading.Thread(target=_try_open, daemon=True)
    thread.start()


if __name__ == "__main__":
    port = _get_server_port(5000)
    print(f"Iniciando a aplicação na porta {port}...")
    _open_browser(port)

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False,
        use_reloader=False,
    )