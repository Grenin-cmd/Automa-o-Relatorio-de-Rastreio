"""Dados do Mapa do dia: trajeto de cada placa, paradas (destacando as sem POI, com motivo
provável e hábito) e trechos com excesso. Só planilhas da SS com coordenadas."""
from __future__ import annotations

from datetime import date
from urllib.parse import quote_plus

import pandas as pd

from mensagem_saidas.habitos import celula, classe_habito, motivo_provavel, nome_da_parada, peso, rotulo_habito
from mensagem_saidas.painel import _eventos
from mensagem_saidas.paradas import detectar_paradas

MAX_PONTOS_TRAJETO = 400
MIN_PARADA_MAPA = 5            # minutos
MIN_SEM_POI = 10               # parada sem POI a partir disto entra na lista (suspeitas / não previstas)
CORES = ("#7c3aed", "#0ea5e9", "#16a34a", "#d97706", "#db2777", "#0d9488", "#4f46e5", "#ca8a04", "#dc2626", "#64748b")


def _num(v) -> float | None:
    try:
        f = float(v)
        return None if pd.isna(f) else f
    except (TypeError, ValueError):
        return None


def tem_coordenadas(df: pd.DataFrame) -> bool:
    return "lat" in df and df["lat"].notna().any()


def links(lat: float, lon: float) -> dict:
    return {"maps": f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}",
            "streetview": f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat:.6f},{lon:.6f}"}


def dados_mapa(df: pd.DataFrame, locais, habitos_por_placa: dict[str, dict], hoje: date) -> dict:
    placas = []
    for i, placa in enumerate(sorted(df["placa"].unique())):
        regs = df[df["placa"] == placa].sort_values("data_hora")
        com_coord = regs[regs["lat"].notna() & regs["lon"].notna()]
        if com_coord.empty:
            continue
        passo = max(1, -(-len(com_coord) // MAX_PONTOS_TRAJETO))   # arredonda para cima: no máximo ~400 pontos
        trajeto = [[round(float(a), 5), round(float(b), 5)] for a, b in zip(com_coord["lat"][::passo], com_coord["lon"][::passo])]
        trajeto.append([round(float(com_coord["lat"].iloc[-1]), 5), round(float(com_coord["lon"].iloc[-1]), 5)])
        habitos = habitos_por_placa.get(placa, {})
        paradas = []
        for p in detectar_paradas(regs, locais):
            if p.lat is None or p.lon is None or p.duracao_min < MIN_PARADA_MAPA:
                continue
            sem_poi = p.local is None and not p.poi_ss
            if sem_poi and p.duracao_min < MIN_SEM_POI:
                continue
            h = habitos.get(celula(p)) or {}
            visitas = int(h.get("visitas") or 0)
            if visitas and (h.get("ultima") or "")[:10] == hoje.isoformat():
                visitas -= 1
            classe = classe_habito(peso(visitas, h.get("ultima"), hoje) if visitas else 0.0)
            nome = nome_da_parada(p)
            m = motivo_provavel(p.poi_ss or nome, p.local.tipo if p.local else None, p.duracao_min, p.chegada, classe)
            paradas.append({
                "lat": p.lat, "lon": p.lon, "sem_poi": sem_poi, "nome": "Sem POI" if sem_poi else nome,
                "endereco": p.endereco or "", "cidade": f"{p.cidade} {p.uf}".strip(),
                "chegada": p.chegada.strftime("%d/%m %H:%M"), "saida": p.saida.strftime("%H:%M") if p.saida else None,
                "t": p.chegada.strftime("%Y-%m-%dT%H:%M"), "duracao_min": round(p.duracao_min),
                "motivo": m.texto, "habito": rotulo_habito(classe, visitas), "classe_habito": classe, **links(p.lat, p.lon),
            })
        excessos = [{"lat": _num(e["lat"]), "lon": _num(e["lon"]), "hora": e["hora"].strftime("%d/%m %H:%M"),
                     "velocidade": int(e["velocidade"] or 0), "duracao_s": e["duracao_s"] or 0, "local": e["local"]}
                    for e in _eventos(regs) if e["tipo"] == "excesso" and _num(e["lat"]) is not None]
        placas.append({"placa": placa, "cor": CORES[i % len(CORES)], "trajeto": trajeto, "paradas": paradas,
                       "excessos": excessos, "painel": f"/?aba=painel&placa={quote_plus(placa)}"})
    sem_poi = sorted(({**p, "placa": pl["placa"], "cor": pl["cor"], "painel": pl["painel"]}
                      for pl in placas for p in pl["paradas"] if p["sem_poi"]), key=lambda p: p["t"])
    return {"placas": placas, "sem_poi": sem_poi}
