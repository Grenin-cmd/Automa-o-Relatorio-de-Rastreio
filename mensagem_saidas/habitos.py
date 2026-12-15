"""Hábitos por placa e motivo provável de cada parada.

- Mapa de hábitos (o "heat" do SIGNAL LOST): a cada planilha, cada parada de 10 min
  ou mais conta uma visita da placa àquele lugar (célula de ~500 m, ou cidade + POI
  quando a planilha não tem coordenadas). O peso esquece aos poucos (3 % por dia sem
  voltar), então hábitos antigos somem sozinhos.
- Motivo provável: Bayes ingênuo com 5 hipóteses (abastecimento, refeição, pernoite/
  descanso, carga/descarga, residência), alimentado só pelo que a planilha mostra:
  palavras do nome do POI/local, duração, hora da chegada e o hábito da placa.
  As probabilidades iniciais são de bom senso de logística e ficam explícitas aqui.
"""
from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime

from mensagem_saidas.paradas import Parada

MIN_PARADA_HABITO = 10          # minutos
ESQUECIMENTO_DIA = 0.97
CELULA_GRAUS = 0.005            # ~500 m

MOTIVOS = ("abastecimento", "refeição", "pernoite/descanso", "carga/descarga", "residência")
_PRIORI = {"abastecimento": .22, "refeição": .2, "pernoite/descanso": .18, "carga/descarga": .28, "residência": .12}

# P(característica | motivo). Cada linha soma 1 dentro da característica.
_NOME = {  # tipo de lugar pelo nome
    "posto":       {"abastecimento": .60, "refeição": .25, "pernoite/descanso": .35, "carga/descarga": .03, "residência": .01},
    "restaurante": {"abastecimento": .08, "refeição": .55, "pernoite/descanso": .15, "carga/descarga": .02, "residência": .01},
    "hotel":       {"abastecimento": .01, "refeição": .03, "pernoite/descanso": .30, "carga/descarga": .01, "residência": .02},
    "residencia":  {"abastecimento": .01, "refeição": .02, "pernoite/descanso": .05, "carga/descarga": .01, "residência": .80},
    "unidade":     {"abastecimento": .05, "refeição": .02, "pernoite/descanso": .10, "carga/descarga": .45, "residência": .02},
    "cliente":     {"abastecimento": .05, "refeição": .08, "pernoite/descanso": .03, "carga/descarga": .40, "residência": .04},
    "nenhum":      {"abastecimento": .04, "refeição": .05, "pernoite/descanso": .04, "carga/descarga": .12, "residência": .10},
}
_DURACAO = {
    "curta":  {"abastecimento": .55, "refeição": .10, "pernoite/descanso": .05, "carga/descarga": .15, "residência": .05},
    "media":  {"abastecimento": .35, "refeição": .60, "pernoite/descanso": .10, "carga/descarga": .35, "residência": .10},
    "longa":  {"abastecimento": .08, "refeição": .28, "pernoite/descanso": .30, "carga/descarga": .40, "residência": .25},
    "noite":  {"abastecimento": .02, "refeição": .02, "pernoite/descanso": .55, "carga/descarga": .10, "residência": .60},
}
_HORA = {
    "madrugada": {"abastecimento": .20, "refeição": .08, "pernoite/descanso": .35, "carga/descarga": .20, "residência": .20},
    "manha":     {"abastecimento": .30, "refeição": .17, "pernoite/descanso": .05, "carga/descarga": .35, "residência": .10},
    "almoco":    {"abastecimento": .15, "refeição": .45, "pernoite/descanso": .05, "carga/descarga": .15, "residência": .10},
    "tarde":     {"abastecimento": .20, "refeição": .10, "pernoite/descanso": .10, "carga/descarga": .20, "residência": .15},
    "noite":     {"abastecimento": .15, "refeição": .20, "pernoite/descanso": .45, "carga/descarga": .10, "residência": .45},
}
_HABITO = {
    "primeira":  {"abastecimento": .45, "refeição": .40, "pernoite/descanso": .35, "carga/descarga": .30, "residência": .05},
    "conhecido": {"abastecimento": .35, "refeição": .35, "pernoite/descanso": .35, "carga/descarga": .35, "residência": .15},
    "habitual":  {"abastecimento": .20, "refeição": .25, "pernoite/descanso": .30, "carga/descarga": .35, "residência": .80},
}


def _norm(t: str) -> str:
    return unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()


def tipo_do_nome(nome: str, tipo_local: str | None = None) -> str:
    if tipo_local in ("MATRIZ", "CD"):
        return "unidade"
    if tipo_local == "POSTO":
        return "posto"
    if tipo_local == "RESTAURANTE":
        return "restaurante"
    n = _norm(nome)
    if n.startswith("RESIDENCIA") or " RESIDENCIA" in n:
        return "residencia"
    if any(p in n for p in ("HOTEL", "POUSADA", "MOTEL", "HOSTEL")):
        return "hotel"
    if any(p in n for p in ("POSTO", "AUTO POSTO", "P.S.", "PETRO", "COMBUST")):
        return "posto"
    if any(p in n for p in ("RESTAURANTE", "CHURRASC", "LANCHONETE", "CANTINA", "PARADA ", "GRILL")):
        return "restaurante"
    if any(p in n for p in ("CECOTI", "MATRIZ", "FONTINI", " CD ", "CD ", "CAMARA FRIA")):
        return "unidade"
    if any(p in n for p in ("SUPERMERC", "ATACAD", "DISTRIBUI", "PADARIA", "MERCADO", "PANIFIC", "MERCEARIA", "LOJA", "COMERCIAL")):
        return "cliente"
    return "nenhum"


def _faixa_duracao(minutos: float) -> str:
    return "curta" if minutos < 20 else "media" if minutos < 75 else "longa" if minutos < 300 else "noite"


def _faixa_hora(h: int) -> str:
    return "madrugada" if h < 5 else "manha" if h < 11 else "almoco" if h < 14 else "tarde" if h < 18 else "noite"


@dataclass
class Motivo:
    nome: str
    prob: float
    hipoteses: dict

    @property
    def texto(self) -> str:
        return f"{self.nome.capitalize()} ({self.prob:.0%})"


def motivo_provavel(nome: str, tipo_local: str | None, duracao_min: float, chegada: datetime, habito: str) -> Motivo:
    evid = (_NOME[tipo_do_nome(nome, tipo_local)], _DURACAO[_faixa_duracao(duracao_min)],
            _HORA[_faixa_hora(chegada.hour)], _HABITO.get(habito, _HABITO["primeira"]))
    log = {m: math.log(_PRIORI[m]) + sum(math.log(e[m]) for e in evid) for m in MOTIVOS}
    maior = max(log.values())
    exp = {m: math.exp(v - maior) for m, v in log.items()}
    total = sum(exp.values())
    post = {m: exp[m] / total for m in MOTIVOS}
    melhor = max(post, key=post.get)
    return Motivo(melhor, post[melhor], post)


# ------------------------------------------------------------------ hábitos
def celula(p: Parada) -> str:
    return celula_ponto(p.lat, p.lon, p.cidade, p.poi_ss)


def celula_ponto(lat, lon, cidade: str | None = "", poi: str | None = "") -> str:
    """Célula de ~500 m (ou cidade + POI quando não há coordenadas)."""
    try:
        if lat is not None and lon is not None and not (math.isnan(float(lat)) or math.isnan(float(lon))):
            return f"{round(float(lat) / CELULA_GRAUS) * CELULA_GRAUS:.3f}|{round(float(lon) / CELULA_GRAUS) * CELULA_GRAUS:.3f}"
    except (TypeError, ValueError):
        pass
    return f"c:{_norm(cidade or '')}|{_norm(poi or '')}"


def mesmo_lugar(a: str | None, b: str | None) -> bool:
    """Duas células iguais ou vizinhas (a posição pode cair na borda de uma célula)."""
    if not a or not b:
        return False
    if a.startswith("c:") or b.startswith("c:"):
        return a == b
    (la, oa), (lb, ob) = (map(float, a.split("|")), map(float, b.split("|")))
    return abs(la - lb) <= CELULA_GRAUS * 1.01 and abs(oa - ob) <= CELULA_GRAUS * 1.01


def link_celula(c: str | None) -> str:
    if not c or c.startswith("c:"):
        return ""
    lat, lon = c.split("|")
    return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"


def nome_da_parada(p: Parada) -> str:
    if p.local is not None:
        return p.local.nome_exibicao
    return p.poi_ss or f"{p.cidade} {p.uf}".strip() or "local sem nome"


def peso(visitas: int, ultima: str | None, hoje: date) -> float:
    if not visitas or not ultima:
        return 0.0
    dias = max(0, (hoje - date.fromisoformat(ultima[:10])).days)
    return visitas * ESQUECIMENTO_DIA ** dias


def classe_habito(peso_atual: float) -> str:
    return "habitual" if peso_atual >= 3 else "conhecido" if peso_atual >= 0.8 else "primeira"


def rotulo_habito(classe: str, visitas: int) -> str:
    return {"habitual": f"Habitual ({visitas}×)", "conhecido": f"Já esteve ({visitas}×)"}.get(classe, "Primeira vez")


def visitas_da_planilha(df, locais) -> list[dict]:
    """Paradas de 10 min ou mais de cada placa, no formato de banco.registrar_habitos."""
    from mensagem_saidas.paradas import detectar_paradas
    visitas = []
    for placa in df["placa"].unique():
        for p in detectar_paradas(df[df["placa"] == placa], locais):
            if p.duracao_min >= MIN_PARADA_HABITO:
                visitas.append({"placa": placa, "celula": celula(p), "nome": nome_da_parada(p), "cidade": p.cidade, "uf": p.uf})
    return visitas


def paradas_com_motivo(regs, locais, habitos: dict[str, dict], hoje: date) -> list[dict]:
    """Paradas da placa com motivo provável e hábito (sem contar a visita de hoje)."""
    from mensagem_saidas.paradas import detectar_paradas
    linhas = []
    for p in detectar_paradas(regs, locais):
        if p.duracao_min < 3:
            continue
        h = habitos.get(celula(p)) or {}
        visitas = int(h.get("visitas") or 0)
        if visitas and (h.get("ultima") or "")[:10] == hoje.isoformat():
            visitas -= 1                       # a visita de hoje não conta como hábito
        classe = classe_habito(peso(visitas, h.get("ultima"), hoje) if visitas else 0.0)
        nome = nome_da_parada(p)
        m = motivo_provavel(p.poi_ss or nome, p.local.tipo if p.local else None, p.duracao_min, p.chegada, classe)
        linhas.append({"chegada": p.chegada, "saida": p.saida, "duracao_min": p.duracao_min, "nome": nome,
                       "cidade": f"{p.cidade} {p.uf}".strip(), "motivo": m, "habito": rotulo_habito(classe, visitas),
                       "classe_habito": classe, "na_lista": p.local is not None})
    return linhas
