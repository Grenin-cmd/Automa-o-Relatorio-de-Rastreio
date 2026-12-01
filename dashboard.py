"""Cálculos do Dashboard: confiabilidade (a partir do Histórico) e destaques da frota
(a partir de uma planilha da SS)."""
from __future__ import annotations

from collections import defaultdict

import pandas as pd

from mensagem_saidas.painel import painel_frota, painel_placa

MINUTOS_POR_MENSAGEM = 30  # estimativa do tempo de montar uma mensagem à mão


def resumo_confiabilidade(hist_carretas: list[dict], hist_supervisores: list[dict]) -> dict:
    registros = list(hist_carretas) + list(hist_supervisores)
    linhas = sum(r["n_placas"] for r in registros)
    editadas = sum(r["n_editadas"] for r in registros)
    por_dia: dict = defaultdict(lambda: [0, 0])
    for r in registros:
        por_dia[r["data"]][0] += r["n_placas"]
        por_dia[r["data"]][1] += r["n_editadas"]
    return {
        "dias": len(por_dia),
        "mensagens": len(registros),
        "linhas": linhas,
        "sem_correcao": linhas - editadas,
        "pct": round(100 * (linhas - editadas) / linhas) if linhas else None,
        "minutos_economizados": len(registros) * MINUTOS_POR_MENSAGEM,
        "por_dia": [{"data": d, "pct": round(100 * (n - e) / n) if n else 0, "linhas": n}
                    for d, (n, e) in sorted(por_dia.items())][-14:],
        "desde": min(por_dia) if por_dia else None,
    }


def destaques_frota(df: pd.DataFrame) -> dict:
    frota = painel_frota(df)
    km = [l["km"] for l in frota if l["km"] is not None]
    km_total = round(sum(km), 1) if km else None
    excessos = sum(l["n_excessos"] for l in frota)
    topo = max(frota, key=lambda l: l["vel_max"])
    pico = painel_placa(df, topo["placa"], com_conducao=False)["pico"]
    lider = max(frota, key=lambda l: l["n_excessos"]) if excessos else None
    # ranking pelo nível de atenção (lógica fuzzy), com o motivo principal
    atencao = sorted(
        ({"placa": l["placa"], "valor": l["atencao"].valor, "nivel": l["atencao"].nivel, "classe": l["atencao"].classe,
          "motivo": (l["atencao"].motivos or [""])[0], "motivos": l["atencao"].motivos} for l in frota),
        key=lambda t: -t["valor"])
    atencao = [t for t in atencao if t["nivel"] != "baixa"][:5]
    inicio, fim = df["data_hora"].min(), df["data_hora"].max()

    partes = [f"De {inicio:%d/%m %H:%M} a {fim:%d/%m %H:%M}, {len(frota)} veículos"]
    partes.append(f" rodaram {km_total:,.0f} km.".replace(",", ".") if km_total is not None else " foram monitorados.")
    if lider:
        pct = round(100 * lider["n_excessos"] / excessos)
        partes.append(f" O {lider['placa']} concentrou {pct}% dos excessos de velocidade.")
    partes.append(f" Maior velocidade da frota: {int(pico['velocidade'])} km/h às {pico['hora']:%H:%M} ({topo['placa']}).")
    return {
        "inicio": inicio, "fim": fim,
        "veiculos": len(frota),
        "km_total": km_total,
        "amarela": sum(l["n_amarela"] for l in frota),
        "vermelha": sum(l["n_vermelha"] for l in frota),
        "excessos": excessos,
        "alertas": sum(l["n_alertas"] for l in frota),
        "pico": {"placa": topo["placa"], "velocidade": int(pico["velocidade"]), "hora": pico["hora"], "link": pico["link"]},
        "lider": {"placa": lider["placa"], "pct_excessos": round(100 * lider["n_excessos"] / excessos)} if lider else None,
        "atencao": atencao,
        "gps_sem_atualizar": [l["placa"] for l in frota if l.get("gps_sem_atualizar")],
        "frase": "".join(partes),
    }
