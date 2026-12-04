"""Leitura de planilhas (CSV/Excel) e gerenciamento de uploads temporários."""
from __future__ import annotations

import csv
import io
import os
import tempfile
import threading
from collections import OrderedDict

import pandas as pd
from utils import normalize_columns


MAX_UPLOAD_BYTES = 100 * 1024 * 1024   # 100 MB
MAX_DATA_ROWS = 500_000
_CACHE_MAX_BYTES = 256 * 1024 * 1024
_CACHE: "OrderedDict[tuple, pd.DataFrame]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _extrair_header_robusto(df: pd.DataFrame) -> pd.DataFrame:
    """Acha a linha de cabeçalho mesmo quando a planilha tem linhas de título antes dela."""
    if df.empty:
        return df
    tokens = ["prefixo", "placa", "identificador", "latitude", "longitude", "lat", "lon", "data", "hora", "timestamp", "velocidade", "speed"]
    for idx, row in df.head(20).iterrows():
        row_text = " ".join(str(cell).strip().lower() for cell in row.fillna("").tolist())
        if len({token for token in tokens if token in row_text}) < 2:
            continue
        header_df = df.iloc[idx:].copy()
        header_df.columns = header_df.iloc[0].fillna("").astype(str)
        return header_df.iloc[1:].reset_index(drop=True)
    return df


def _ler_csv(source, sample: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin1"):
        try:
            amostra = sample.decode(encoding)
        except UnicodeDecodeError:
            continue
        try:
            separador = csv.Sniffer().sniff(amostra[:65536], delimiters=",;\t|").delimiter
        except csv.Error:
            primeira = next((linha for linha in amostra.splitlines() if linha.strip()), "")
            separador = max([",", ";", "\t", "|"], key=primeira.count) if primeira else ";"
        try:
            if hasattr(source, "seek"):
                source.seek(0)
            return pd.read_csv(source, encoding=encoding, sep=separador, header=None, nrows=MAX_DATA_ROWS + 2)
        except (UnicodeDecodeError, pd.errors.EmptyDataError):
            continue
        except (pd.errors.ParserError, ValueError):
            # Linhas com mais campos que o cabeçalho (ex.: exportação de POIs da SS, em que o raio
            # não tem nome no cabeçalho) ou aspas soltas: lê com largura fixa pela linha mais longa.
            try:
                if hasattr(source, "seek"):
                    source.seek(0)
                largura = max((linha.count(separador) for linha in amostra.splitlines() if linha.strip()), default=0) + 3
                df = pd.read_csv(source, encoding=encoding, sep=separador, header=None, names=list(range(largura)),
                                 nrows=MAX_DATA_ROWS + 2, engine="python", quoting=csv.QUOTE_NONE, dtype=str)
                return df.dropna(axis=1, how="all")
            except (UnicodeDecodeError, pd.errors.ParserError, pd.errors.EmptyDataError, ValueError):
                continue
    raise ValueError("Não foi possível ler o CSV. Verifique a codificação (UTF-8, cp1252 ou latin-1), "
                     "o separador e se o arquivo contém uma linha de cabeçalho válida.")


# Textos que a SS (e outros fornecedores) põem na coluna POI quando NÃO há POI.
SEM_POI = {"", "nao informado", "não informado", "sem poi", "nenhum", "-", "--", "n/a", "na", "nan", "none", "null"}
_COLUNAS_POI = ("poi", "ponto_de_interesse", "ponto_interesse", "referencia")


def eh_sem_poi(valor) -> bool:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return True
    return str(valor).strip().lower() in SEM_POI


def limpar_sem_poi(df: pd.DataFrame) -> pd.DataFrame:
    """Troca "Não informado" (e afins) por vazio nas colunas de POI, para nenhuma
    análise tratar isso como nome de lugar."""
    for col in df.columns:
        if str(col) in _COLUNAS_POI or str(col).startswith("poi") and "dist" not in str(col):
            df[col] = df[col].where(~df[col].map(eh_sem_poi), None)
    return df


def _normalizar_lido(df: pd.DataFrame) -> pd.DataFrame:
    df = _extrair_header_robusto(df)
    if len(df) > MAX_DATA_ROWS:
        raise ValueError(f"A planilha excede o limite de {MAX_DATA_ROWS:,} registros. Divida o arquivo em partes menores."
                         .replace(",", "."))
    return limpar_sem_poi(normalize_columns(df))


def _ler(source, nome: str, tamanho: int, amostra: bytes) -> pd.DataFrame:
    if tamanho > MAX_UPLOAD_BYTES:
        raise ValueError("O arquivo excede o limite de 100 MB. Divida a planilha em partes menores.")
    extensao = os.path.splitext(nome)[1].lower()
    if extensao == ".csv":
        df = _ler_csv(source, amostra)
        if len(df.columns) < 2:
            raise ValueError("O CSV deve ter mais de uma coluna. Verifique o separador do arquivo.")
        return _normalizar_lido(df)
    if extensao in {".xls", ".xlsx"}:
        try:
            df = pd.read_excel(source, engine="calamine", header=None, nrows=MAX_DATA_ROWS + 2)
        except (ImportError, ValueError):
            if hasattr(source, "seek"):
                source.seek(0)
            df = pd.read_excel(source, header=None, nrows=MAX_DATA_ROWS + 2)
        return _normalizar_lido(df)
    raise ValueError("Formato não suportado. Use CSV ou Excel.")


def carregar_arquivo(uploaded_file) -> pd.DataFrame:
    """Lê CSV/Excel (caminho ou upload). Para caminhos, guarda o resultado em cache
    enquanto o arquivo não muda (cada aba não relê a planilha)."""
    if isinstance(uploaded_file, str):
        caminho = uploaded_file
        if not os.path.exists(caminho):
            raise FileNotFoundError(f"Arquivo não encontrado: {caminho}.")
        info = os.stat(caminho)
        chave = (os.path.abspath(caminho), info.st_size, info.st_mtime_ns)
        with _CACHE_LOCK:
            if chave in _CACHE:
                _CACHE.move_to_end(chave)
                return _CACHE[chave].copy()
        with open(caminho, "rb") as fh:
            amostra = fh.read(65536)
        df = _ler(caminho, caminho, info.st_size, amostra)
        with _CACHE_LOCK:
            _CACHE[chave] = df
            while len(_CACHE) > 1 and sum(int(d.memory_usage(deep=True).sum()) for d in _CACHE.values()) > _CACHE_MAX_BYTES:
                _CACHE.popitem(last=False)
        return df.copy()

    nome = uploaded_file.filename
    if not nome:
        raise ValueError("Nenhum arquivo selecionado.")
    dados = uploaded_file.read()
    return _ler(io.BytesIO(dados), nome, len(dados), dados[:65536])


def salvar_upload(uploaded_file) -> str:
    dados = uploaded_file.read()
    _, extensao = os.path.splitext(uploaded_file.filename)
    extensao = extensao.lower() if extensao else ".csv"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=extensao)
    tmp.write(dados)
    tmp.flush()
    tmp.close()
    return tmp.name


def remover_temporario(caminho: str | None) -> None:
    """Remove um arquivo temporário de upload, ignorando se já não existir.
    Só apaga arquivos dentro do diretório temporário do sistema."""
    if not caminho:
        return
    tmp_dir = os.path.realpath(tempfile.gettempdir())
    real = os.path.realpath(caminho)
    if os.path.commonpath([tmp_dir, real]) != tmp_dir:
        return
    try:
        os.unlink(real)
    except OSError:
        pass
