"""Sincronização dos cadastros por uma pasta compartilhada (rede do setor, OneDrive...).

Cada computador continua com o próprio banco (rápido e funciona sem rede). Os
CADASTROS também ficam num arquivo na pasta compartilhada, e a cada sincronização
é feita uma comparação em três vias, registro a registro:

    local (este computador) × remoto (arquivo da pasta) × base (como estava na última sincronização)

- só o remoto mudou  → traz para cá (inclusive exclusões);
- só o local mudou   → leva para a pasta;
- os dois mudaram    → fica a versão deste computador (raro: mesma linha alterada nos dois).

Assim alterações e exclusões feitas em computadores diferentes se juntam sem uma
apagar a outra. O banco NUNCA fica na rede: só este arquivo pequeno, gravado de
forma atômica (arquivo temporário + troca) e com trava para duas gravações não
se atropelarem. Histórico, backups e usuários continuam em cada computador.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime

import banco
from config import data_dir

ARQUIVO_REMOTO = "AnaliseFrotas_cadastros.json"
ARQUIVO_TRAVA = "AnaliseFrotas_cadastros.lock"
ARQUIVO_BASE = "sincronizacao_base.json"
ARQUIVO_CONFIG = "config_local.json"
TRAVA_VENCIDA_S = 60
INTERVALO_AUTOMATICO_S = 300

# tabela -> colunas que formam a chave
TABELAS = {
    "pois": ("id",),
    "regras_refinamento": ("id",),
    "supervisores": ("id",),
    "vinculos_supervisor": ("placa",),
    "residencias_placa": ("placa",),
    "hoteis_placa": ("placa", "cidade"),
    "habitos_locais": ("placa", "celula"),
    "metricas_diarias": ("data", "placa"),
    "usuarios": ("id",),          # só o hash da senha vai para a pasta, nunca a senha
}
ORDEM_APLICAR = ("usuarios", "supervisores", "vinculos_supervisor", "pois", "regras_refinamento", "residencias_placa", "hoteis_placa",
                 "habitos_locais", "metricas_diarias")
ARQUIVO_LOCAIS = "locais.csv"

_LOCK = threading.Lock()
_ESTADO = {"ultima": None, "resultado": None, "erro": None, "ultima_tentativa": 0.0, "backup_setor": None}


# ------------------------------------------------------------------ configuração
def _ler_json(caminho: str, padrao):
    try:
        with open(caminho, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return padrao


def _gravar_json_atomico(caminho: str, dados) -> None:
    temporario = f"{caminho}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(temporario, "w", encoding="utf-8") as fh:
        json.dump(dados, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(temporario, caminho)


def pasta_compartilhada() -> str:
    """Pasta configurada (variável PASTA_COMPARTILHADA ou tela de Sincronização)."""
    return (os.environ.get("PASTA_COMPARTILHADA") or _ler_json(os.path.join(data_dir(), ARQUIVO_CONFIG), {}).get(
        "pasta_compartilhada") or "").strip()


def definir_pasta(pasta: str) -> None:
    pasta = (pasta or "").strip().strip('"')
    if pasta:
        if not os.path.isdir(pasta):
            raise ValueError("Pasta não encontrada. Confira o caminho (ex.: \\\\servidor\\setor\\AnaliseFrotas).")
        teste = os.path.join(pasta, f".teste-escrita-{os.getpid()}")
        try:
            with open(teste, "w") as fh:
                fh.write("ok")
            os.unlink(teste)
        except OSError:
            raise ValueError("Sem permissão para gravar nesta pasta.") from None
    caminho = os.path.join(data_dir(), ARQUIVO_CONFIG)
    config = _ler_json(caminho, {})
    if pasta:
        config["pasta_compartilhada"] = pasta
    else:
        config.pop("pasta_compartilhada", None)
    _gravar_json_atomico(caminho, config)


NOMES_TABELAS = {"pois": "Base de POIs", "regras_refinamento": "Regras de texto", "supervisores": "Supervisores",
                 "vinculos_supervisor": "Vínculos placa × supervisor", "residencias_placa": "Residências aprendidas",
                 "hoteis_placa": "Hotéis lembrados", "habitos_locais": "Hábitos por placa", "metricas_diarias": "Números diários (Semana)", "usuarios": "Usuários"}


def comparativo() -> dict:
    """Quantos cadastros de cada tipo existem aqui e no arquivo da pasta (para conferir a sincronização)."""
    try:
        local = fotografia_local()
    except Exception as erro:
        return {"erro": f"não foi possível ler o banco deste computador: {erro}"}
    pasta = pasta_compartilhada()
    remoto_doc = _ler_json(os.path.join(pasta, ARQUIVO_REMOTO), None) if pasta else None
    remoto = (remoto_doc or {}).get("dados", {})
    linhas = [{"nome": NOMES_TABELAS.get(t, t), "aqui": len(local.get(t, {})),
               "pasta": len(remoto.get(t, {})) if remoto_doc is not None else None} for t in TABELAS]
    linhas.append({"nome": "Lista de locais (locais.csv)", "aqui": 1 if local.get("_locais_csv") else 0,
                   "pasta": (1 if remoto.get("_locais_csv") else 0) if remoto_doc is not None else None})
    return {"linhas": linhas, "arquivo_existe": remoto_doc is not None,
            "atualizado_em": (remoto_doc or {}).get("atualizado_em")}


def estado() -> dict:
    return dict(_ESTADO, pasta=pasta_compartilhada(), arquivo=os.path.join(pasta_compartilhada(), ARQUIVO_REMOTO)
                if pasta_compartilhada() else None, pasta_dados=data_dir())


# ------------------------------------------------------------------ fotografias
def _chave(linha: dict, colunas: tuple[str, ...]) -> str:
    return "\x1f".join(str(linha[c]) for c in colunas)


def _normalizar(valor):
    return round(valor, 7) if isinstance(valor, float) else valor


def fotografia_local() -> dict:
    """Cadastros deste computador: {tabela: {chave: linha}} + o locais.csv."""
    conn = banco.get_connection()
    try:
        banco._criar_tabelas_supervisores(conn)
        dados = {}
        for tabela, chave in TABELAS.items():
            linhas = [dict(r) for r in conn.execute(f"SELECT * FROM {tabela}").fetchall()]  # noqa: S608 (nomes fixos)
            dados[tabela] = {_chave(l, chave): {k: _normalizar(v) for k, v in l.items()} for l in linhas}
    finally:
        conn.close()
    caminho = os.path.join(data_dir(), ARQUIVO_LOCAIS)
    try:
        with open(caminho, "rb") as fh:
            dados["_locais_csv"] = fh.read().decode("utf-8-sig", errors="replace")
    except OSError:
        dados["_locais_csv"] = None
    return dados


def _mesclar(local, remoto, base):
    """Três vias para um valor qualquer. Retorna (resultado, conflito?)."""
    if local == remoto:
        return local, False
    if local == base:
        return remoto, False
    if remoto == base:
        return local, False
    return local, True


def mesclar(local: dict, remoto: dict, base: dict) -> tuple[dict, int]:
    resultado, conflitos = {}, 0
    for tabela in TABELAS:
        l, r, b = local.get(tabela, {}), remoto.get(tabela, {}), base.get(tabela, {})
        tab = {}
        for chave in set(l) | set(r) | set(b):
            valor, conflito = _mesclar(l.get(chave), r.get(chave), b.get(chave))
            conflitos += conflito
            if valor is not None:
                tab[chave] = valor
        resultado[tabela] = tab
    valor, conflito = _mesclar(local.get("_locais_csv"), remoto.get("_locais_csv"), base.get("_locais_csv"))
    resultado["_locais_csv"] = valor
    _um_por_nome(resultado, remoto, "usuarios")
    trocas = _um_por_nome(resultado, remoto, "supervisores")
    for chave, v in list(resultado.get("vinculos_supervisor", {}).items()):   # vínculos do supervisor duplicado
        if v.get("supervisor_id") in trocas:
            resultado["vinculos_supervisor"][chave] = {**v, "supervisor_id": trocas[v["supervisor_id"]]}
    return resultado, conflitos + conflito


def _um_por_nome(resultado: dict, remoto: dict, tabela: str) -> dict[str, str]:
    """Nomes são únicos (ex.: o "admin" criado em cada computador). Com dois ids para o mesmo
    nome, fica o que já estava na pasta (o compartilhado). Retorna {id descartado: id mantido}."""
    por_nome: dict[str, list[str]] = {}
    for chave, linha in resultado.get(tabela, {}).items():
        por_nome.setdefault(str(linha.get("nome", "")).strip().casefold(), []).append(chave)
    trocas = {}
    for chaves in por_nome.values():
        if len(chaves) < 2:
            continue
        mantida = sorted(chaves, key=lambda k: (k not in remoto.get(tabela, {}), k))[0]
        for k in chaves:
            if k != mantida:
                trocas[resultado[tabela][k]["id"]] = resultado[tabela][mantida]["id"]
                del resultado[tabela][k]
    return trocas


def aplicar_local(atual: dict, novo: dict) -> dict:
    """Grava no banco deste computador o que mudou de `atual` para `novo`."""
    contagem = {"novos": 0, "alterados": 0, "apagados": 0}
    conn = banco.get_connection()
    try:
        banco._criar_tabelas_supervisores(conn)
        for tabela in reversed(ORDEM_APLICAR):          # exclusões: dependentes primeiro
            chave = TABELAS[tabela]
            for k in set(atual.get(tabela, {})) - set(novo.get(tabela, {})):
                linha = atual[tabela][k]
                conn.execute(f"DELETE FROM {tabela} WHERE " + " AND ".join(f"{c} = ?" for c in chave),  # noqa: S608
                             [linha[c] for c in chave])
                contagem["apagados"] += 1
        for tabela in ORDEM_APLICAR:                     # inclusões/alterações: referenciados primeiro
            existentes = {r[1] for r in conn.execute(f"PRAGMA table_info({tabela})").fetchall()}
            for k, linha in novo.get(tabela, {}).items():
                antes = atual.get(tabela, {}).get(k)
                if antes == linha:
                    continue
                colunas = [c for c in linha if c in existentes]   # coluna nova de uma versão mais recente: ignora
                conn.execute(f"INSERT OR REPLACE INTO {tabela} ({', '.join(colunas)}) VALUES ({', '.join('?' * len(colunas))})",  # noqa: S608
                             [linha[c] for c in colunas])
                contagem["alterados" if antes else "novos"] += 1
        conn.commit()
    finally:
        conn.close()
    if novo.get("_locais_csv") is not None and novo.get("_locais_csv") != atual.get("_locais_csv"):
        caminho = os.path.join(data_dir(), ARQUIVO_LOCAIS)
        temporario = caminho + ".tmp"
        with open(temporario, "w", encoding="utf-8-sig", newline="") as fh:
            fh.write(novo["_locais_csv"])
        os.replace(temporario, caminho)
        contagem["alterados"] += 1
    banco.invalidar_cache_pois()
    banco.invalidar_cache_regras()
    return contagem


# ------------------------------------------------------------------ trava na pasta
def _travar(pasta: str, tentativas: int = 20) -> str | None:
    caminho = os.path.join(pasta, ARQUIVO_TRAVA)
    for _ in range(tentativas):
        try:
            fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {datetime.now().isoformat()}".encode())
            os.close(fd)
            return caminho
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(caminho) > TRAVA_VENCIDA_S:   # quem travou caiu no meio
                    os.unlink(caminho)
                    continue
            except OSError:
                pass
            time.sleep(0.25)
    return None


def _hash(dados) -> str:
    return hashlib.sha256(json.dumps(dados, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ------------------------------------------------------------------ sincronizar
def sincronizar() -> dict:
    """Junta os cadastros deste computador com os da pasta compartilhada.
    Nunca levanta exceção: o resultado (ou o erro) fica em estado()."""
    pasta = pasta_compartilhada()
    if not pasta:
        return {"ok": False, "erro": "Pasta compartilhada não configurada."}
    with _LOCK:
        _ESTADO["ultima_tentativa"] = time.time()
        trava = None
        try:
            if not os.path.isdir(pasta):
                raise OSError("pasta compartilhada indisponível agora (rede desconectada?)")
            trava = _travar(pasta)
            if trava is None:
                raise OSError("outro computador está sincronizando; tente de novo em instantes")
            caminho_remoto = os.path.join(pasta, ARQUIVO_REMOTO)
            caminho_base = os.path.join(data_dir(), ARQUIVO_BASE)
            remoto_doc = _ler_json(caminho_remoto, None)
            remoto = (remoto_doc or {}).get("dados", {})
            base = _ler_json(caminho_base, {}) if remoto_doc is not None else {}
            local = fotografia_local()
            novo, conflitos = mesclar(local, remoto, base)
            contagem = aplicar_local(local, novo)
            if remoto_doc is None or _hash(novo) != _hash(remoto):
                _gravar_json_atomico(caminho_remoto, {"versao": 1, "atualizado_em": datetime.now().isoformat(timespec="seconds"),
                                                      "dados": novo})
                enviados = True
            else:
                enviados = False
            _gravar_json_atomico(caminho_base, novo)
            resultado = {"ok": True, "recebidos": contagem, "enviados": enviados, "conflitos": conflitos,
                         "registros": sum(len(novo.get(t, {})) for t in TABELAS)}
            _ESTADO.update(ultima=datetime.now(), resultado=resultado, erro=None)
            return resultado
        except Exception as erro:  # sincronizar nunca derruba o sistema
            _ESTADO.update(erro=str(erro))
            print(f"[Sincronização] {erro}")
            import registro
            registro.aviso(f"Sincronização: {erro}")
            return {"ok": False, "erro": str(erro)}
        finally:
            if trava:
                try:
                    os.unlink(trava)
                except OSError:
                    pass


def sincronizar_em_segundo_plano() -> None:
    if not pasta_compartilhada() or _LOCK.locked():
        return
    threading.Thread(target=sincronizar, daemon=True).start()


def talvez_sincronizar() -> None:
    """Chamado a cada página: sincroniza se a última tentativa foi há mais de 5 minutos."""
    if pasta_compartilhada() and time.time() - _ESTADO["ultima_tentativa"] > INTERVALO_AUTOMATICO_S:
        _ESTADO["ultima_tentativa"] = time.time()
        sincronizar_em_segundo_plano()


# ------------------------------------------------------------------ backup na pasta do setor
PASTA_BACKUPS_SETOR = "backups"


def nome_computador() -> str:
    import re
    import socket
    nome = os.environ.get("COMPUTERNAME") or socket.gethostname() or "computador"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", nome)[:60]


def copiar_backup(hoje=None) -> str | None:
    """Copia o backup do dia (da pasta de dados) para <pasta do setor>/backups/<computador>/,
    guardando os 30 mais recentes. Nunca levanta exceção; retorna o caminho copiado."""
    import shutil
    from datetime import date as _date
    pasta = pasta_compartilhada()
    if not pasta:
        return None
    try:
        hoje = hoje or _date.today()
        banco.fazer_backup_diario(hoje)              # garante o backup local do dia
        nome = f"poi_store_{hoje:%Y-%m-%d}.db"
        origem = os.path.join(data_dir(), banco.PASTA_BACKUPS, nome)
        if not os.path.exists(origem) or not os.path.isdir(pasta):
            return None
        destino_dir = os.path.join(pasta, PASTA_BACKUPS_SETOR, nome_computador())
        os.makedirs(destino_dir, exist_ok=True)
        destino = os.path.join(destino_dir, nome)
        if not os.path.exists(destino):
            temporario = destino + f".tmp-{os.getpid()}"
            shutil.copy2(origem, temporario)
            os.replace(temporario, destino)
        antigos = sorted(n for n in os.listdir(destino_dir) if n.startswith("poi_store_") and n.endswith(".db"))
        for velho in antigos[:-banco.BACKUPS_MANTIDOS]:
            try:
                os.unlink(os.path.join(destino_dir, velho))
            except OSError:
                pass
        _ESTADO["backup_setor"] = destino
        return destino
    except Exception as erro:
        import registro
        registro.aviso(f"Backup na pasta do setor: {erro}")
        return None
