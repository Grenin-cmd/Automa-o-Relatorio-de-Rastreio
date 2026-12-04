"""Painel da viagem: pico de velocidade, faixa amarela/vermelha, excessos e alertas
a partir dos eventos da exportação da SS."""
from __future__ import annotations

from urllib.parse import quote_plus

import pandas as pd

from analise_conducao import analisar_conducao, comparar_placas
from geo import haversine_metros
from mensagem_saidas.atencao import atencao_do_painel
from mensagem_saidas.constantes import (CATEGORIAS_PASSEIO, CATEGORIAS_PESADOS, LIMITE_PASSEIO_KMH,
                                        LIMITE_VELOCIDADE_KMH, VEL_PARADO_KMH)
from mensagem_saidas.locais import normalizar_nome_poi

_ALERTAS = ("FURTO", "BATENDO TRANSMISSAO", "EXCEDE", "VIOLACAO", "PANICO", "BATERIA", "DESCONECT")


def tipo_evento(evento: str | None) -> str | None:
    e = normalizar_nome_poi(evento)
    if not e or e.startswith("TRACKING"):
        return None
    if "FAIXA AMARELA" in e:
        return "amarela"
    if "FAIXA VERMELHA" in e:
        return "vermelha"
    if e.startswith("EXCESSO VELOCIDADE") or e.startswith("EXCESSO DE VELOCIDADE"):
        return "excesso_inicio"
    if e.startswith("RETORNOU VELOCIDADE"):
        return "excesso_fim"
    if any(a in e for a in _ALERTAS):
        return "alerta"
    return None


def link_mapa(lat, lon, endereco: str = "") -> str:
    if lat is not None and lon is not None and not pd.isna(lat) and not pd.isna(lon):
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
    return f"https://www.google.com/maps/search/?api=1&query={quote_plus(endereco or '')}"


def _local(r) -> str:
    poi, dist = r.get("poi_ss"), r.get("poi_ss_dist_m")
    if poi and dist is not None and dist <= 300:
        return f"{poi} ({int(dist)} m)"
    return r.get("endereco") or f"{r.get('cidade', '')} {r.get('uf', '')}".strip()


def _km(regs: pd.DataFrame) -> float | None:
    if regs["lat"].isna().all():
        return None
    pts = regs.dropna(subset=["lat", "lon"])[["lat", "lon"]].to_numpy()
    total = sum(haversine_metros(a[0], a[1], b[0], b[1]) for a, b in zip(pts[:-1], pts[1:]))
    return round(total / 1000.0, 1)


def _tempos(regs: pd.DataFrame) -> tuple[float, float]:
    """(minutos em movimento, minutos parado), atribuindo cada intervalo ao estado do registro inicial."""
    horas = regs["data_hora"].tolist()
    vel = regs["velocidade_kmh"].tolist()
    mov = par = 0.0
    for i in range(len(horas) - 1):
        delta = (horas[i + 1] - horas[i]).total_seconds() / 60.0
        if vel[i] is not None and not pd.isna(vel[i]) and vel[i] > VEL_PARADO_KMH:
            mov += delta
        else:
            par += delta
    return round(mov), round(par)


MAX_INTERVALO_EXCESSO_S = 180   # trechos acima do limite a menos disto (mesmo com oscilação abaixo) são o mesmo episódio
DURACAO_MAX_REGISTRO_S = 120    # cada registro acima do limite conta no máximo isto de duração


def limite_velocidade(regs: pd.DataFrame) -> float:
    """95 km/h para carretas/caminhões e 110 km/h para os carros dos supervisores: pela categoria da
    planilha da SS ("Pesados", "Carreta" × "Passeio", "Pickup") ou, sem categoria, pelo vínculo de supervisor."""
    cats = {normalizar_nome_poi(c) for c in regs.get("categoria", pd.Series(dtype=str)).dropna().astype(str) if str(c).strip()}
    if any(c.startswith(CATEGORIAS_PESADOS) for c in cats):
        return float(LIMITE_VELOCIDADE_KMH)
    if any(c.startswith(CATEGORIAS_PASSEIO) for c in cats):
        return float(LIMITE_PASSEIO_KMH)
    try:
        import banco
        if not regs.empty and str(regs["placa"].iloc[0]) in banco.nomes_por_placa():
            return float(LIMITE_PASSEIO_KMH)
    except Exception:
        pass
    return float(LIMITE_VELOCIDADE_KMH)


def episodios_excesso(regs: pd.DataFrame, limite: float | None = None) -> list[dict]:
    """Episódios de excesso calculados pela velocidade (acima de `limite`, ou seja 96 km/h ou mais),
    sem depender do aviso de excesso da SS (que dispara já nos 95)."""
    limite = limite_velocidade(regs) if limite is None else limite
    linhas = regs.sort_values("data_hora").to_dict("records")
    episodios, atual = [], None
    for i, r in enumerate(linhas):
        v = r.get("velocidade_kmh")
        acima = v is not None and not pd.isna(v) and v > limite
        if acima:
            prox = linhas[i + 1]["data_hora"] if i + 1 < len(linhas) else r["data_hora"]
            dur = min(max((prox - r["data_hora"]).total_seconds(), 0), DURACAO_MAX_REGISTRO_S) or 30
            if atual is not None and (r["data_hora"] - atual["fim"]).total_seconds() <= MAX_INTERVALO_EXCESSO_S:
                atual["fim"] = r["data_hora"]
                atual["duracao_s"] += dur
                if v > atual["velocidade"]:
                    atual.update(velocidade=float(v), pico_registro=r)
            else:
                if atual is not None:
                    episodios.append(atual)
                atual = {"inicio": r["data_hora"], "fim": r["data_hora"], "duracao_s": dur, "velocidade": float(v), "pico_registro": r}
    if atual is not None:
        episodios.append(atual)
    saida = []
    for e in episodios:
        p = e.pop("pico_registro")
        saida.append({**e, "duracao_s": int(e["duracao_s"]), "local": _local(p), "lat": p.get("lat"), "lon": p.get("lon"),
                      "link": link_mapa(p.get("lat"), p.get("lon"), p.get("endereco", ""))})
    return saida


def _eventos(regs: pd.DataFrame, limite: float | None = None) -> list[dict]:
    """Ocorrências: faixas e alertas vêm dos eventos da SS; excessos, da velocidade acima do limite do veículo."""
    limite = limite_velocidade(regs) if limite is None else limite
    eventos = []
    for r in regs.to_dict("records"):
        tipo = tipo_evento(r.get("evento"))
        if tipo in ("amarela", "vermelha", "alerta"):
            eventos.append({"hora": r["data_hora"], "velocidade": r.get("velocidade_kmh"), "local": _local(r),
                            "link": link_mapa(r.get("lat"), r.get("lon"), r.get("endereco", "")), "descricao": r.get("evento", ""),
                            "lat": r.get("lat"), "lon": r.get("lon"), "tipo": tipo, "duracao_s": None})
    for e in episodios_excesso(regs, limite):
        eventos.append({"hora": e["inicio"], "velocidade": e["velocidade"], "local": e["local"], "link": e["link"],
                        "descricao": f"Acima de {limite:.0f} km/h", "lat": e["lat"], "lon": e["lon"],
                        "tipo": "excesso", "duracao_s": e["duracao_s"]})
    eventos.sort(key=lambda e: e["hora"])
    return eventos


def gps_sem_atualizar(regs: pd.DataFrame, minutos: int = 10) -> bool:
    """True se o veículo andou (> 20 km/h) por mais de `minutos` com a mesma coordenada:
    sinal de rastreador sem atualizar a posição."""
    if regs["lat"].isna().all():
        return False
    andando = regs[(regs["velocidade_kmh"] > 20) & regs["lat"].notna()]
    for _, grupo in andando.groupby([andando["lat"].round(5), andando["lon"].round(5)]):
        if (grupo["data_hora"].max() - grupo["data_hora"].min()).total_seconds() / 60 > minutos:
            return True
    return False


def painel_placa(df: pd.DataFrame, placa: str, com_conducao: bool = True) -> dict:
    regs = df[df["placa"] == placa].sort_values("data_hora")
    limite = limite_velocidade(regs)
    eventos = _eventos(regs, limite)
    idx = regs["velocidade_kmh"].idxmax()
    pico = regs.loc[idx].to_dict()
    mov, par = _tempos(regs)
    contagens = {t: sum(1 for e in eventos if e["tipo"] == t) for t in ("amarela", "vermelha", "excesso", "alerta")}
    resultado = {
        "placa": placa, "limite": limite,
        "inicio": regs["data_hora"].min(), "fim": regs["data_hora"].max(),
        "pico": {"velocidade": pico["velocidade_kmh"], "hora": pico["data_hora"], "local": _local(pico),
                 "link": link_mapa(pico.get("lat"), pico.get("lon"), pico.get("endereco", ""))},
        "contagens": contagens,
        "km": _km(regs),
        "gps_sem_atualizar": gps_sem_atualizar(regs),
        "mov_min": mov, "parado_min": par,
        "serie": [{"t": h.strftime("%Y-%m-%dT%H:%M:%S"), "v": None if pd.isna(v) else float(v)}
                  for h, v in zip(regs["data_hora"], regs["velocidade_kmh"])],
        "eventos": eventos,
        "conducao": _conducao(regs) if com_conducao else {},
    }
    resultado["atencao"] = atencao_do_painel(resultado)
    return resultado


def _dur(segundos: float) -> str:
    m = int(round(segundos / 60))
    return "menos de 1min" if m < 1 else (f"{m // 60}h {m % 60:02d}min" if m >= 60 else f"{m}min")


def _conducao(regs: pd.DataFrame) -> dict:
    """Indicadores do motor de condução: episódios de excesso, passagens por POIs,
    distribuição de velocidade, tempo parado com ignição ligada e pontos de atenção."""
    try:
        r = analisar_conducao(regs)
    except Exception as erro:  # o painel continua funcionando sem estes indicadores
        print(f"[Painel] Análise de condução indisponível: {erro}")
        import registro
        registro.erro("Painel: análise de condução indisponível", erro)
        return {}
    limiar = r.get("limiar_poi_curta_segundos") or 0
    visitas = [v for v in r.get("visitas_poi") or [] if (v.get("permanencia_segundos") or 0) >= limiar]
    tempos = r.get("tempos") or {}
    limite = limite_velocidade(regs)
    eps = episodios_excesso(regs, limite)
    episodios = [{"inicio": e["inicio"].strftime("%d/%m/%Y %H:%M"), "fim": e["fim"].strftime("%d/%m/%Y %H:%M"),
                  "duracao": _dur(e["duracao_s"]), "duracao_segundos": e["duracao_s"], "pico": e["velocidade"],
                  "local_principal": e["local"]} for e in eps]
    recomendacoes = [t for t in r.get("recomendacoes") or []
                     if not t.startswith("Sem dados suficientes") and "excesso" not in t.lower()]
    if eps:
        total = sum(e["duracao_s"] for e in eps)
        recomendacoes.insert(0, f"{len(eps)} episódio(s) acima de {limite:.0f} km/h, somando {_dur(total)}; "
                                f"pico de {max(e['velocidade'] for e in eps):.0f} km/h.")
    return {
        "episodios": episodios,
        "visitas": visitas,
        "distribuicao": r.get("distribuicao_velocidade") or [],
        "parado_ignicao": tempos.get("parado_ignicao"),
        "velocidade_media_movimento": r.get("velocidade_media_movimento"),
        "pontos_atencao": recomendacoes,
    }


def painel_frota(df: pd.DataFrame) -> list[dict]:
    try:
        parado = {c["placa"]: c["parado_ignicao"] for c in comparar_placas(df)}
    except Exception:
        parado = {}
    linhas = []
    for placa in sorted(df["placa"].unique()):
        p = painel_placa(df, placa, com_conducao=False)
        linhas.append({"placa": placa, "vel_max": p["pico"]["velocidade"], "hora_max": p["pico"]["hora"],
                       "n_amarela": p["contagens"]["amarela"], "n_vermelha": p["contagens"]["vermelha"],
                       "n_excessos": p["contagens"]["excesso"], "n_alertas": p["contagens"]["alerta"],
                       "km": p["km"], "mov_min": p["mov_min"], "gps_sem_atualizar": p["gps_sem_atualizar"],
                       "parado_ignicao": parado.get(placa) or p["conducao"].get("parado_ignicao"),
                       "atencao": atencao_do_painel(p, parado.get(placa))})
    return linhas
