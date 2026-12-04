"""Configuração da aplicação: carrega o .env e define os diretórios.

Deve ser importado antes dos demais módulos do sistema, para que as
variáveis do .env (chaves de IA etc.) já estejam disponíveis.
"""
from __future__ import annotations

import os
import sys

from dotenv import load_dotenv

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(dotenv_path=os.path.join(BASE_DIR, ".env"), override=True)

PASTA_DADOS_PADRAO = "AnaliseFrotas"
# O que mora na pasta de dados (e é trazido da pasta do programa na primeira vez).
ARQUIVOS_DE_DADOS = ("poi_store.db", ".secret_key", "locais.csv", "config_local.json")
PASTAS_DE_DADOS = ("backups",)


# .env salvo na pasta de dados também vale (sobrevive às atualizações do programa)
if os.environ.get("RASTREIO_DATA_DIR") is None and getattr(sys, "frozen", False):
    load_dotenv(dotenv_path=os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local"),
        "AnaliseFrotas", ".env"), override=False)


def static_folder() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "static")  # type: ignore[attr-defined]
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def template_folder() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "templates")  # type: ignore[attr-defined]
    return "templates"


_MIGRADO = {"feito": False}


def _pasta_dados_executavel() -> str:
    raiz = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(raiz, PASTA_DADOS_PADRAO)


_TABELAS_CONTEUDO = ("pois", "supervisores", "vinculos_supervisor", "regras_refinamento",
                     "historico_mensagens", "historico_supervisores")


def conteudo_do_banco(caminho: str) -> int:
    """Quantos registros de conteúdo (cadastros + histórico) o banco tem; -1 se não abrir."""
    import sqlite3
    try:
        conn = sqlite3.connect(f"file:{caminho}?mode=ro", uri=True)
    except sqlite3.Error:
        return -1
    total = 0
    try:
        for tabela in _TABELAS_CONTEUDO:
            try:
                total += conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]  # noqa: S608 (nomes fixos)
            except sqlite3.Error:
                pass
    finally:
        conn.close()
    return total


def migrar_dados(origem: str, destino: str) -> list[str]:
    """Copia o banco e os demais dados da pasta do programa para a pasta de dados.

    Copia quando a pasta de dados ainda não tem banco OU quando o banco dela está vazio
    (criado ao abrir o programa antes de colocar o poi_store.db ao lado dele) e o da
    pasta do programa tem conteúdo. O banco vazio é guardado com outro nome, nunca apagado."""
    import shutil
    from datetime import datetime
    copiados: list[str] = []
    banco_origem, banco_destino = os.path.join(origem, "poi_store.db"), os.path.join(destino, "poi_store.db")
    if os.path.abspath(origem) == os.path.abspath(destino) or not os.path.exists(banco_origem):
        return copiados
    substituir = False
    if os.path.exists(banco_destino):
        if conteudo_do_banco(banco_destino) != 0 or conteudo_do_banco(banco_origem) <= 0:
            return copiados
        substituir = True
        os.replace(banco_destino, os.path.join(destino, f"poi_store_vazio_{datetime.now():%Y%m%d_%H%M%S}.db"))
    os.makedirs(destino, exist_ok=True)
    for nome in ARQUIVOS_DE_DADOS:
        alvo = os.path.join(destino, nome)
        if os.path.exists(os.path.join(origem, nome)) and (nome == "poi_store.db" or not (substituir and os.path.exists(alvo))):
            shutil.copy2(os.path.join(origem, nome), alvo)
            copiados.append(nome)
    for nome in PASTAS_DE_DADOS:
        if os.path.isdir(os.path.join(origem, nome)) and not os.path.exists(os.path.join(destino, nome)):
            shutil.copytree(os.path.join(origem, nome), os.path.join(destino, nome))
            copiados.append(nome + "/")
    return copiados


def data_dir() -> str:
    """Pasta dos dados (banco, chave secreta, locais.csv, backups, configuração local).

    No executável ela fica FORA da pasta do programa (%LOCALAPPDATA%\\AnaliseFrotas),
    para que trocar o executável numa atualização não perca nada. Na primeira vez,
    o banco que estiver ao lado do executável é copiado para lá. Pode ser trocada
    com RASTREIO_DATA_DIR (testes, servidores ou outra pasta de sua escolha)."""
    customizado = os.environ.get("RASTREIO_DATA_DIR")
    if customizado:
        os.makedirs(customizado, exist_ok=True)
        return customizado
    if getattr(sys, "frozen", False):
        pasta = _pasta_dados_executavel()
        if not _MIGRADO["feito"]:
            _MIGRADO["feito"] = True
            try:
                copiados = migrar_dados(BASE_DIR, pasta)
                if copiados:
                    print(f"[Dados] Dados trazidos da pasta do programa para {pasta}: {', '.join(copiados)}")
            except OSError as erro:
                print(f"[Dados] Não foi possível copiar os dados para {pasta}: {erro}")
        os.makedirs(pasta, exist_ok=True)
        return pasta
    return os.path.dirname(os.path.abspath(__file__))


def pasta_visivel() -> str:
    """Onde o usuário procura arquivos de recuperação (redefinir_senha.txt, senha
    temporária): ao lado do executável; em testes/desenvolvimento, a pasta de dados."""
    if getattr(sys, "frozen", False) and not os.environ.get("RASTREIO_DATA_DIR"):
        return BASE_DIR
    return data_dir()
