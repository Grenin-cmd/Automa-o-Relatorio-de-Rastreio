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
    """Números de um dia por placa (guardados para a Semana e o relatório semanal)."""
    from mensagem_saidas.atencao import _minutos
    from mensagem_saidas.paradas import detectar_paradas
    linhas = []
    for l in painel_frota(df):
        regs = df[df["placa"] == l["placa"]]
        paradas = detectar_paradas(regs, locais)
        saida = paradas[0].saida if paradas and paradas[0].saida is not None else None
        painel = painel_placa(df, l["placa"], com_conducao=False)
        excessos = [e for e in painel["eventos"] if e["tipo"] == "excesso"]
        maior = max(excessos, key=lambda e: (e["velocidade"] or 0, e["duracao_s"] or 0)) if excessos else None
        sem_poi = [p for p in paradas if p.local is None and not p.poi_ss and p.duracao_min >= 10]
        a = l["atencao"]
        linhas.append({
            "placa": l["placa"], "tipo": tipo, "pico": float(l["vel_max"] or 0),
            "excesso_min": round(sum((e["duracao_s"] or 0) for e in excessos) / 60, 1), "episodios": len(excessos),
            "faixas": int(l["n_amarela"] + l["n_vermelha"]), "km": l["km"], "mov_min": round(l["mov_min"] or 0),
            "atencao": a.valor, "nivel": a.nivel, "motivo": (a.motivos or [""])[0], "limite": painel["limite"],
            "saida": saida.isoformat(timespec="minutes") if saida is not None else None,
            "maior_excesso": {"pico": round(maior["velocidade"] or 0), "hora": maior["hora"].strftime("%Y-%m-%dT%H:%M"),
                              "duracao_min": round((maior["duracao_s"] or 0) / 60, 1), "local": maior["local"],
                              "link": maior["link"]} if maior else None,
            "sem_poi": len(sem_poi),
            "motor_min": round(_minutos(l.get("parado_ignicao")), 1) if l.get("parado_ignicao") else None,
            "paradas_sem_poi": [{"chegada": p.chegada.strftime("%Y-%m-%dT%H:%M"), "duracao_min": round(p.duracao_min),
                                 "local": (p.endereco or f"{p.cidade} {p.uf}").strip(),
                                 "link": f"https://www.google.com/maps/search/?api=1&query={p.lat},{p.lon}" if p.lat is not None else ""}
                                for p in sem_poi][:10],
        })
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


def resumo_relatorio(metricas: list[dict], vinculados: set[str] | None = None) -> dict:
    """Números da semana para o relatório do gestor. `vinculados`: placas dos carros dos supervisores."""
    vinculados = vinculados or set()
    from collections import defaultdict as _dd
    por_placa = _dd(list)
    for m in metricas:
        por_placa[m["placa"]].append(m)
    placas = []
    for placa, dias in por_placa.items():
        maior = max((d["maior_excesso"] for d in dias if d.get("maior_excesso")), key=lambda e: (e["pico"], e["duracao_min"]), default=None)
        placas.append({
            "placa": placa, "dias": len(dias),
            "tipo": "supervisores" if (placa in vinculados or any(d.get("tipo") == "supervisores" for d in dias)
                                       or max((d.get("limite") or 95) for d in dias) >= 110) else "carretas", "km": round(sum(d["km"] or 0 for d in dias)),
            "horas": round(sum(d["mov_min"] or 0 for d in dias) / 60, 1),
            "episodios": sum(d.get("episodios") or 0 for d in dias), "excesso_min": round(sum(d["excesso_min"] or 0 for d in dias)),
            "pico": max((d["pico"] or 0) for d in dias), "limite": max((d.get("limite") or 95) for d in dias),
            "faixas": sum(d["faixas"] or 0 for d in dias), "sem_poi": sum(d.get("sem_poi") or 0 for d in dias),
            "motor_min": round(sum(d.get("motor_min") or 0 for d in dias)),
            "atencao_media": round(100 * sum(d["atencao"] or 0 for d in dias) / len(dias)),
            "dias_alta": sum(1 for d in dias if d["nivel"] in ("alta", "crítica")), "maior": maior,
        })
    placas.sort(key=lambda p: (-p["atencao_media"], -p["excesso_min"]))
    excessos = sorted(({**d["maior_excesso"], "placa": d["placa"], "limite": d.get("limite") or 95}
                       for d in metricas if d.get("maior_excesso")), key=lambda e: (-e["pico"], -e["duracao_min"]))[:10]
    paradas = sorted(({**p, "placa": d["placa"]} for d in metricas for p in (d.get("paradas_sem_poi") or [])),
                     key=lambda p: -p["duracao_min"])[:12]
    # saídas fora do costume em TODOS os dias da semana (cada dia comparado com os anteriores da placa)
    fora = []
    for placa, dias in por_placa.items():
        anteriores = []
        for d in sorted(dias, key=lambda x: x["data"]):
            m = _minutos_saida(d.get("saida"), d["data"])
            if m is None:
                continue
            if len(anteriores) >= 2:
                mediana = sorted(anteriores)[len(anteriores) // 2]
                if abs(m - mediana) >= 60:
                    fora.append({"placa": placa, "data": d["data"], "saida": _hhmm(m), "costume": _hhmm(mediana), "diferenca_min": m - mediana})
            anteriores.append(m)
    totais = {"veiculos": len(placas), "km": sum(p["km"] for p in placas), "horas": round(sum(p["horas"] for p in placas)),
              "episodios": sum(p["episodios"] for p in placas), "excesso_min": sum(p["excesso_min"] for p in placas),
              "sem_poi": sum(p["sem_poi"] for p in placas), "motor_min": sum(p["motor_min"] for p in placas),
              "motor_max": max((p for p in placas if p["motor_min"]), key=lambda p: p["motor_min"], default=None),
              "pico": max(placas, key=lambda p: p["pico"]) if placas else None,
              "dias": len({m["data"] for m in metricas})}
    grupos = []
    for tipo, nome in (("carretas", "Carretas"), ("supervisores", "Carros dos supervisores")):
        lista = [p for p in placas if p["tipo"] == tipo]
        if lista:
            grupos.append({"nome": nome, "placas": lista, "km": sum(p["km"] for p in lista), "episodios": sum(p["episodios"] for p in lista),
                           "excesso_min": sum(p["excesso_min"] for p in lista)})
    return {"placas": placas, "grupos": grupos, "excessos": excessos, "paradas": paradas,
            "fora": sorted(fora, key=lambda f: f["data"]), "totais": totais}


def comparar_semanas(atual: dict, anterior: dict) -> dict:
    """Variação de cada número da semana contra a semana anterior: {chave: {"antes", "pct", "subiu"}}."""
    saida = {}
    for chave in ("km", "horas", "episodios", "excesso_min", "sem_poi", "motor_min"):
        antes, agora = anterior.get(chave) or 0, atual.get(chave) or 0
        pct = round(100 * (agora - antes) / antes) if antes else None
        saida[chave] = {"antes": antes, "pct": pct, "subiu": agora > antes, "igual": agora == antes}
    saida["veiculos"] = anterior.get("veiculos") or 0
    return saida


# ------------------------------------------------------------ gráficos do relatório (SVG estático, sai igual no PDF)
def _esc(t) -> str:
    from html import escape
    return escape(str(t), quote=True)


def svg_barras(itens: list[tuple[str, float]], formato=lambda v: f"{v:.0f}", cor: str = "#7c3aed",
               largura: int = 330, altura: int = 150) -> str:
    """Barras verticais finas, base no zero, cantos arredondados no topo, valor sobre cada barra."""
    if not itens:
        return ""
    m = {"l": 8, "r": 8, "t": 18, "b": 22}
    maximo = max((v for _, v in itens), default=0) or 1
    n = len(itens)
    passo = (largura - m["l"] - m["r"]) / n
    barra = min(28.0, passo * 0.6)
    base = altura - m["b"]
    partes = [f'<svg viewBox="0 0 {largura} {altura}" width="100%" role="img" xmlns="http://www.w3.org/2000/svg">',
              f'<line x1="{m["l"]}" x2="{largura - m["r"]}" y1="{base}" y2="{base}" stroke="#cbd5e1" stroke-width="1"/>']
    for i, (rotulo, valor) in enumerate(itens):
        cx = m["l"] + passo * i + passo / 2
        h = (base - m["t"]) * (valor / maximo)
        x = cx - barra / 2
        if h > 0:
            r = min(4, h)
            partes.append(f'<path d="M{x:.1f},{base} V{base - h + r:.1f} Q{x:.1f},{base - h:.1f} {x + r:.1f},{base - h:.1f} '
                          f'H{x + barra - r:.1f} Q{x + barra:.1f},{base - h:.1f} {x + barra:.1f},{base - h + r:.1f} V{base} Z" fill="{cor}">'
                          f'<title>{_esc(rotulo)}: {_esc(formato(valor))}</title></path>')
        partes.append(f'<text x="{cx:.1f}" y="{base - h - 4:.1f}" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">{_esc(formato(valor))}</text>')
        partes.append(f'<text x="{cx:.1f}" y="{altura - 7}" text-anchor="middle" font-size="9.5" fill="#64748b">{_esc(rotulo)}</text>')
    partes.append("</svg>")
    return "".join(partes)


def svg_barras_deitadas(itens: list[tuple[str, float]], formato=lambda v: f"{v:.0f}", cor: str = "#b91c1c",
                        largura: int = 690, linha: int = 22) -> str:
    """Ranking em barras horizontais: rótulo à esquerda, barra a partir do zero, valor no fim da barra."""
    if not itens:
        return ""
    rot, val = 92, 70
    altura = linha * len(itens) + 6
    maximo = max(v for _, v in itens) or 1
    util = largura - rot - val
    partes = [f'<svg viewBox="0 0 {largura} {altura}" width="100%" role="img" xmlns="http://www.w3.org/2000/svg">']
    for i, (rotulo, valor) in enumerate(itens):
        y = i * linha + 4
        w = max(2.0, util * valor / maximo)
        partes.append(f'<text x="0" y="{y + 13}" font-size="10.5" font-family="JetBrains Mono, monospace" font-weight="600" fill="#0f172a">{_esc(rotulo)}</text>')
        partes.append(f'<rect x="{rot}" y="{y + 3}" width="{w:.1f}" height="12" rx="4" fill="{cor}"><title>{_esc(rotulo)}: {_esc(formato(valor))}</title></rect>')
        partes.append(f'<text x="{rot + w + 6:.1f}" y="{y + 13}" font-size="10" fill="#0f172a">{_esc(formato(valor))}</text>')
    partes.append("</svg>")
    return "".join(partes)


def graficos_relatorio(metricas: list[dict], rel: dict) -> dict:
    """SVGs do relatório semanal: km por dia, tempo acima do limite por dia e ranking de excesso das carretas."""
    from collections import defaultdict as _dd
    km, exc = _dd(float), _dd(float)
    for m in metricas:
        km[m["data"]] += m["km"] or 0
        exc[m["data"]] += m["excesso_min"] or 0
    dias = sorted(km)
    rotulo = lambda d: f"{d[8:10]}/{d[5:7]}"
    duracao = lambda v: (f"{int(v // 60)}h{int(v % 60):02d}" if v >= 60 else f"{v:.0f} min")
    carretas = next((g["placas"] for g in rel.get("grupos", []) if g["nome"] == "Carretas"), [])
    ranking = sorted(((p["placa"], p["excesso_min"]) for p in carretas if p["excesso_min"] > 0), key=lambda x: -x[1])[:8]
    return {
        "km": svg_barras([(rotulo(d), km[d]) for d in dias], lambda v: f"{v:,.0f}".replace(",", "."), "#7c3aed"),
        "excesso": svg_barras([(rotulo(d), exc[d]) for d in dias], duracao, "#b91c1c"),
        "ranking": svg_barras_deitadas(ranking, duracao, "#b91c1c"),
        "motor": svg_barras_deitadas(sorted(((p["placa"], p["motor_min"]) for p in rel.get("placas", []) if p.get("motor_min")),
                                            key=lambda x: -x[1])[:8], duracao, "#b45309"),
    }
