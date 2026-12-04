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
    # atenção sempre de UM dia (o último), para planilha de vários dias não somar tudo
    frota_dia = painel_frota(ultimo_dia(df)) if dia_operacional(df["data_hora"]).nunique() > 1 else frota
    km = [l["km"] for l in frota if l["km"] is not None]
    km_total = round(sum(km), 1) if km else None
    excessos = sum(l["n_excessos"] for l in frota)
    topo = max(frota, key=lambda l: l["vel_max"])
    pico = painel_placa(df, topo["placa"], com_conducao=False)["pico"]
    lider = max(frota, key=lambda l: l["n_excessos"]) if excessos else None
    # ranking pelo nível de atenção (lógica fuzzy), com o motivo principal
    atencao = sorted(
        ({"placa": l["placa"], "valor": l["atencao"].valor, "nivel": l["atencao"].nivel, "classe": l["atencao"].classe,
          "motivo": (l["atencao"].motivos or [""])[0], "motivos": l["atencao"].motivos} for l in frota_dia),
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


# ------------------------------------------------------------------ Semana
def dia_operacional(serie_datas: pd.Series) -> pd.Series:
    """Dia da mensagem de cada registro: das 21:00 de um dia às 21:00 do seguinte (como a mensagem do dia)."""
    return (serie_datas + pd.Timedelta(hours=3)).dt.date


def ultimo_dia(df: pd.DataFrame) -> pd.DataFrame:
    """Só os registros do último dia operacional da planilha (planilha de vários dias)."""
    if df.empty:
        return df
    dias = dia_operacional(df["data_hora"])
    return df[dias == dias.max()]


def metricas_por_dia(df: pd.DataFrame, locais, tipo: str) -> dict:
    """{dia: números por placa}. Planilha de vários dias vira um registro por dia, não um dia somado."""
    if df.empty:
        return {}
    dias = dia_operacional(df["data_hora"])
    return {dia: metricas_da_planilha(df[dias == dia], locais, tipo) for dia in sorted(dias.unique())
            if (dias == dia).sum() >= 5}


def metricas_da_planilha(df: pd.DataFrame, locais, tipo: str) -> list[dict]:
    """Números de um dia por placa (guardados para a visão Semana)."""
    from mensagem_saidas.paradas import detectar_paradas
    linhas = []
    for l in painel_frota(df):
        regs = df[df["placa"] == l["placa"]]
        paradas = detectar_paradas(regs, locais)
        saida = paradas[0].saida if paradas and paradas[0].saida is not None else None
        excesso_min = sum((e.get("duracao_s") or 0) for e in painel_placa(df, l["placa"], com_conducao=False)["eventos"]
                          if e["tipo"] == "excesso") / 60
        a = l["atencao"]
        linhas.append({"placa": l["placa"], "tipo": tipo, "pico": float(l["vel_max"] or 0), "excesso_min": round(excesso_min, 1),
                       "faixas": int(l["n_amarela"] + l["n_vermelha"]), "km": l["km"], "mov_min": round(l["mov_min"] or 0),
                       "atencao": a.valor, "nivel": a.nivel, "motivo": (a.motivos or [""])[0],
                       "saida": saida.isoformat(timespec="minutes") if saida is not None else None})
    return linhas


def _minutos_saida(saida_iso: str | None, dia_iso: str) -> int | None:
    """Minutos desde a meia-noite do dia da mensagem (saída de ontem fica negativa)."""
    if not saida_iso:
        return None
    from datetime import date as _d, datetime as _dt
    s = _dt.fromisoformat(saida_iso)
    return (s.date() - _d.fromisoformat(dia_iso)).days * 1440 + s.hour * 60 + s.minute


def _hhmm(minutos: int) -> str:
    m = minutos % 1440
    return f"{m // 60:02d}:{m % 60:02d}" + (" de ontem" if minutos < 0 else "")


def resumo_semana(metricas: list[dict], dias: int = 7) -> dict:
    """Mapa de calor da atenção por placa e dia, tendência e saídas fora do costume."""
    datas = sorted({m["data"] for m in metricas})[-dias:]
    if not datas:
        return {"datas": [], "placas": [], "fora_do_costume": [], "total_excesso_min": 0, "lider_excesso": None}
    por_placa: dict = defaultdict(dict)
    for m in metricas:
        por_placa[m["placa"]][m["data"]] = m
    linhas, fora = [], []
    for placa, dias_placa in por_placa.items():
        celulas = [dias_placa.get(d) for d in datas]
        valores = [c["atencao"] for c in celulas if c and c["atencao"] is not None]
        if not valores:
            continue
        media = sum(valores) / len(valores)
        ultimo, anteriores = valores[-1], valores[:-1]
        tendencia = "estavel"
        if anteriores:
            base = sum(anteriores) / len(anteriores)
            tendencia = "subindo" if ultimo - base > 0.12 else "descendo" if base - ultimo > 0.12 else "estavel"
        excesso = sum((c["excesso_min"] or 0) for c in celulas if c)
        linhas.append({"placa": placa, "celulas": celulas, "media": round(media, 3), "tendencia": tendencia,
                       "excesso_min": round(excesso), "km": round(sum((c["km"] or 0) for c in celulas if c))})
        # saída de hoje × costume (mediana dos dias anteriores com saída)
        hoje = dias_placa.get(datas[-1])
        saidas = [(d, _minutos_saida(dias_placa[d]["saida"], d)) for d in sorted(dias_placa) if d < datas[-1] and dias_placa[d].get("saida")]
        saidas = [(d, m) for d, m in saidas if m is not None][-10:]
        m_hoje = _minutos_saida(hoje["saida"], datas[-1]) if hoje else None
        if m_hoje is not None and len(saidas) >= 2:
            ordenadas = sorted(m for _, m in saidas)
            mediana = ordenadas[len(ordenadas) // 2]
            if abs(m_hoje - mediana) >= 60:
                fora.append({"placa": placa, "hoje": _hhmm(m_hoje), "costume": _hhmm(mediana),
                             "diferenca_min": m_hoje - mediana})
    linhas.sort(key=lambda l: -l["media"])
    lider = max(linhas, key=lambda l: l["excesso_min"]) if linhas and max(l["excesso_min"] for l in linhas) > 0 else None
    return {"datas": datas, "placas": linhas, "fora_do_costume": sorted(fora, key=lambda f: -abs(f["diferenca_min"])),
            "total_excesso_min": sum(l["excesso_min"] for l in linhas), "lider_excesso": lider}
