"""Locais fixos da mensagem (unidades da empresa e destinos frequentes) e
nomes/tipos derivados do POI da SS para todo o resto (spec v2 §2, opção B)."""
from __future__ import annotations

import csv
import io
import os
import re

from mensagem_saidas.constantes import RAIO_PADRAO_M
from mensagem_saidas.locais import Local, normalizar_nome_poi

# (nome na mensagem, gênero, tipo, nomes do POI na SS, latitude, longitude, raio)
_FIXOS = [
    ("Matriz", "a", "MATRIZ", ["CECOTI MATRIZ", "CAMARA FRIA MATRIZ"], None, None, 250),
    ("CD de Contagem", "o", "CD", ["CECOTI CD CONTAGEM"], None, None, 150),
    ("CD de Uberlândia", "o", "CD", ["CECOTI CD UBERLANDIA"], None, None, 250),
    ("CD Supermercados BH em Contagem MG", "o", "CD", ["CD Mart Minas Contagem"], None, None, 300),
    ("CD Supermercado BH em Contagem MG", "o", "CD", ["CD SUPERMERCADO BH"], None, None, 250),
    ("Fontini em São Francisco de Paula MG", "a", "CD", ["FONTINI AGILMAX SFP"], None, None, 250),
    ("CEMA Central Mineira Atacadista em Ribeirão das Neves", "a", "CD", ["CEMA CENTRAL MINEIRA ATACADISTA"], None, None, 250),
    ("Cemil em Patos de Minas MG", "a", "CLIENTE", ["CEMIL"], None, None, 250),
    ("Posto Caxuxa na BR-262 em Luz MG", "o", "POSTO", ["POSTO CAXUXA LUZ BR-262 EM LUZ", "RESTAURANTE CAXUXA"], None, None, 250),
    ("Restaurante Ponto do Peixe em Nova Serrana MG", "o", "RESTAURANTE", ["RESTAURANTE PONTO DO PEIXE"], None, None, 250),
    ("Posto Dom Pedro na SP-065 em Atibaia SP", "o", "POSTO", [], -23.10011, -46.60962, 300),
]

LOCAIS: list[Local] = [
    Local(id=f"u:{i}", nome_exibicao=n, genero=g, tipo=t, aliases_ss=tuple(a), latitude=la, longitude=lo,
          raio_m=float(r), cadastrado_na_ss=bool(a))
    for i, (n, g, t, a, la, lo, r) in enumerate(_FIXOS)
]

_MINUSCULAS = {"em", "de", "da", "do", "das", "dos", "e", "na", "no", "nas", "nos", "a", "o"}
_UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN",
        "RS", "RO", "RR", "SC", "SP", "SE", "TO"}
_SIGLAS = _UFS | {"CD", "BR", "II", "III", "IV", "LTDA", "ME", "SA"}


def _palavra(p: str, primeira: bool) -> str:
    if not p:
        return p
    if p != p.upper():               # já tem minúsculas: respeita como veio
        return p
    if any(ch.isdigit() for ch in p) or "." in p or p in _SIGLAS:
        return p
    minusc = p.lower()
    if minusc in _MINUSCULAS and not primeira:
        return minusc
    return minusc[:1].upper() + minusc[1:]


def formatar_nome_ss(nome: str) -> str:
    """'POSTO JALÉ BR-262 EM ARAÚJOS' -> 'Posto Jalé BR-262 em Araújos' (siglas e números mantidos).
    Partes separadas por '/', '(' ou ')' são tratadas uma a uma: 'LUZIA/MG' -> 'Luzia/MG'."""
    texto = " ".join(str(nome).split())
    partes = re.split(r"([\s/()]+)", texto)
    saida, primeira = [], True
    for parte in partes:
        if not parte or re.fullmatch(r"[\s/()]+", parte):
            saida.append(parte)
            continue
        saida.append(_palavra(parte, primeira))
        primeira = False
    return "".join(saida)


def tipo_por_nome(nome: str) -> str:
    n = normalizar_nome_poi(nome)
    palavras = set(re.split(r"[\s\-/]+", n))
    if n.startswith("CD ") or "CD" in palavras:
        return "CD"
    if "MATRIZ" in palavras:
        return "MATRIZ"
    if "POSTO" in palavras or n.startswith("P.S.") or n.startswith("PS "):
        return "POSTO"
    if palavras & {"RESTAURANTE", "CHURRASCARIA", "LANCHONETE"}:
        return "RESTAURANTE"
    return "OUTRO"


def local_da_ss(poi_ss: str) -> Local:
    """Local derivado de um POI da SS que não está na lista fixa."""
    chave = normalizar_nome_poi(poi_ss)
    return Local(id=f"ss:{chave}", nome_exibicao=formatar_nome_ss(poi_ss), genero="o", tipo=tipo_por_nome(poi_ss),
                 aliases_ss=(poi_ss,), latitude=None, longitude=None, raio_m=float(RAIO_PADRAO_M), cadastrado_na_ss=True)


# ---------------------------------------------------------------------------
# Lista de locais editável (locais.csv na pasta do programa)
# ---------------------------------------------------------------------------
ARQUIVO_LOCAIS = "locais.csv"
CABECALHO = ["Nome na SS", "Nome na mensagem", "Artigo", "Tipo", "Raio (m)", "Latitude", "Longitude"]
_TIPOS_ROTULO = {"MATRIZ": "Matriz", "CD": "CD", "POSTO": "Posto", "RESTAURANTE": "Restaurante", "CLIENTE": "Cliente", "OUTRO": "Outro"}


def _numero(texto: str) -> float | None:
    texto = (texto or "").strip().replace(",", ".")
    return float(texto) if texto else None


def ler_locais_csv(texto: str) -> list[Local]:
    """Lê o locais.csv (separador ';', como o Excel em português salva).
    Erros apontam a linha: 'Linha 3: Tipo "Galpão" inválido…'."""
    leitor = csv.reader(io.StringIO(texto.lstrip("\ufeff")), delimiter=";")
    linhas = list(leitor)
    if not linhas or [c.strip() for c in linhas[0][:len(CABECALHO)]] != CABECALHO:
        raise ValueError("Linha 1: o cabeçalho precisa ser: " + "; ".join(CABECALHO))
    locais = []
    for n, cols in enumerate(linhas[1:], start=2):
        if not any(c.strip() for c in cols):
            continue
        cols = (cols + [""] * len(CABECALHO))[:len(CABECALHO)]
        nomes_ss, nome, artigo, tipo, raio, lat, lon = (c.strip() for c in cols)
        if not nome:
            raise ValueError(f"Linha {n}: preencha o Nome na mensagem.")
        if artigo.lower() not in ("do", "da"):
            raise ValueError(f'Linha {n}: Artigo "{artigo}" inválido (use do ou da).')
        tipo_chave = normalizar_nome_poi(tipo)
        if tipo_chave not in _TIPOS_ROTULO:
            raise ValueError(f'Linha {n}: Tipo "{tipo}" inválido (use {", ".join(_TIPOS_ROTULO.values())}).')
        try:
            raio_m, latitude, longitude = _numero(raio) or float(RAIO_PADRAO_M), _numero(lat), _numero(lon)
        except ValueError:
            raise ValueError(f"Linha {n}: Raio, Latitude e Longitude precisam ser números.") from None
        aliases = tuple(a.strip() for a in nomes_ss.split("|") if a.strip())
        if not aliases and (latitude is None or longitude is None):
            raise ValueError(f"Linha {n}: informe o Nome na SS ou latitude e longitude.")
        locais.append(Local(id=f"u:{n}", nome_exibicao=nome, genero="a" if artigo.lower() == "da" else "o", tipo=tipo_chave,
                            aliases_ss=aliases, latitude=latitude, longitude=longitude, raio_m=raio_m,
                            cadastrado_na_ss=bool(aliases)))
    return locais


def escrever_locais_csv(locais: list[Local]) -> str:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", lineterminator="\n")
    escritor.writerow(CABECALHO)
    for l in locais:
        def num(v):
            return "" if v is None else str(v).replace(".", ",")
        escritor.writerow([" | ".join(l.aliases_ss), l.nome_exibicao, "da" if l.genero == "a" else "do",
                           _TIPOS_ROTULO.get(l.tipo, "Outro"), num(int(l.raio_m) if float(l.raio_m).is_integer() else l.raio_m),
                           num(l.latitude), num(l.longitude)])
    return saida.getvalue()


def _decodificar(dados: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return dados.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Não foi possível ler o arquivo (salve como CSV).")


def locais_atuais(pasta: str | None = None) -> tuple[list[Local], str | None]:
    """Locais do locais.csv da pasta do programa (criado com a lista padrão se não
    existir). Com erro no arquivo, usa a lista padrão e devolve a mensagem de erro."""
    if pasta is None:
        from config import data_dir
        pasta = data_dir()
    caminho = os.path.join(pasta, ARQUIVO_LOCAIS)
    if not os.path.exists(caminho):
        try:
            with open(caminho, "w", encoding="cp1252", newline="") as fh:
                fh.write(escrever_locais_csv(LOCAIS))
        except OSError:
            pass
        return list(LOCAIS), None
    try:
        with open(caminho, "rb") as fh:
            return ler_locais_csv(_decodificar(fh.read())), None
    except (OSError, ValueError) as erro:
        return list(LOCAIS), f"locais.csv com erro ({erro}). Usando a lista padrão."
