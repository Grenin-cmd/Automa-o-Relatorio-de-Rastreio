"""Registro de erros em `erros.log` (na pasta de dados), para diagnosticar problemas
sem depender da janela do console. Só leitura para o resto do sistema: registrar
nunca derruba nada (como a telemetria do SIGNAL LOST)."""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

ARQUIVO = "erros.log"
_NOME = "analise_frotas"


def caminho() -> str:
    from config import data_dir
    return os.path.join(data_dir(), ARQUIVO)


def logger() -> logging.Logger:
    log = logging.getLogger(_NOME)
    destino = caminho()
    atual = next((h for h in log.handlers if isinstance(h, RotatingFileHandler)), None)
    if atual is not None and getattr(atual, "baseFilename", "") != os.path.abspath(destino):
        log.removeHandler(atual)
        atual.close()
        atual = None
    if atual is None:
        try:
            h = RotatingFileHandler(destino, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%d/%m/%Y %H:%M:%S"))
            log.addHandler(h)
        except OSError:
            pass
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


def erro(contexto: str, exc: BaseException | None = None) -> None:
    """Registra um erro com o rastro completo (traceback)."""
    try:
        if exc is not None:
            logger().error(contexto, exc_info=(type(exc), exc, exc.__traceback__))
        else:
            logger().exception(contexto)
    except Exception:
        pass


def aviso(texto: str) -> None:
    try:
        logger().warning(texto)
    except Exception:
        pass


def ultimas_linhas(n: int = 200) -> str:
    try:
        with open(caminho(), encoding="utf-8", errors="replace") as fh:
            return "".join(fh.readlines()[-n:])
    except OSError:
        return ""
