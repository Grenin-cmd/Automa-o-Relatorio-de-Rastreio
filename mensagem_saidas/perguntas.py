"""Perguntas sobre a viagem de uma placa, respondidas com os dados do painel.

Sem IA as respostas saem direto dos números calculados; com a IA ligada
(AI_ENABLED e chave configurada) a pergunta vai junto com os indicadores
agregados e, se a IA falhar, volta a resposta local.
"""
from __future__ import annotations

import unicodedata

from analise_conducao import analisar_conducao, pergunta_relacionada, responder_com_dados

FORA_DO_ESCOPO = "Posso responder só sobre a viagem desta placa: velocidade, excessos, faixas, paradas, POIs, km e tempos."


def _norm(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()
    return " ".join(texto.split())


def _hm(minutos: float | None) -> str:
    minutos = int(round(minutos or 0))
    return f"{minutos // 60}h{minutos % 60:02d}" if minutos >= 60 else f"{minutos} min"


def _tem(texto: str, *termos: str) -> bool:
    palavras = set(texto.replace("?", " ").replace(",", " ").split())
    return any((t in palavras) if len(t) <= 3 else (t in texto) for t in termos)


def resposta_local(pergunta: str, painel: dict) -> str | None:
    """Responde com os números do painel; None se a pergunta não for reconhecida."""
    q = _norm(pergunta)
    c = painel.get("conducao") or {}
    pico = painel.get("pico") or {}
    if _tem(q, "motor ligado", "ignicao"):
        return f"Ficou parado com o motor ligado por {c['parado_ignicao']}." if c.get("parado_ignicao") else "Não há dados de ignição suficientes."
    if _tem(q, "maxima", "pico", "mais rapido", "maior velocidade"):
        hora = pico.get("hora")
        quando = f" às {hora.strftime('%H:%M')} de {hora.strftime('%d/%m')}" if hora is not None else ""
        onde = f", em {pico['local']}" if pico.get("local") else ""
        return f"A velocidade máxima foi {int(pico.get('velocidade') or 0)} km/h{quando}{onde}."
    if _tem(q, "excesso", "acima do limite", "correu"):
        eps = c.get("episodios") or []
        if not eps:
            n = (painel.get("contagens") or {}).get("excesso", 0)
            return f"Foram {n} excesso(s) de velocidade registrados." if n else "Não houve excesso de velocidade registrado."
        maior = max(eps, key=lambda e: e.get("pico") or 0)
        return (f"Foram {len(eps)} episódio(s) de excesso. O maior pico foi {int(maior['pico'])} km/h "
                f"em {maior['inicio']} ({maior.get('local_principal') or 'local não informado'}).")
    if _tem(q, "faixa amarela", "faixa vermelha", "faixa"):
        cont = painel.get("contagens") or {}
        return f"Faixa amarela: {cont.get('amarela', 0)} vez(es). Faixa vermelha: {cont.get('vermelha', 0)} vez(es)."
    if _tem(q, "poi", "onde parou", "onde passou", "passou", "visitou", "cd", "matriz", "permanencia"):
        visitas = c.get("visitas") or []
        if not visitas:
            return "Não há passagens por POIs da SS com 3 min ou mais nesta planilha."
        partes = [f"{v['nome']} ({v['data'][:5]} {v['entrada']}–{v['saida']}, {v['permanencia']})" for v in visitas[:8]]
        extra = f" e mais {len(visitas) - 8}" if len(visitas) > 8 else ""
        return "Passagens por POIs: " + "; ".join(partes) + extra + "."
    if _tem(q, "km", "quilomet", "distancia", "rodou"):
        km = painel.get("km")
        return f"Rodou cerca de {km} km nesta planilha." if km is not None else "A planilha não tem coordenadas para calcular os km."
    if _tem(q, "parado", "parada", "parou"):
        return f"Ficou {_hm(painel.get('parado_min'))} parado e {_hm(painel.get('mov_min'))} em movimento."
    if _tem(q, "movimento", "andando", "andou", "rodando"):
        return f"Ficou {_hm(painel.get('mov_min'))} em movimento."
    if _tem(q, "media"):
        media = c.get("velocidade_media_movimento")
        return f"A velocidade média em movimento foi {media:.0f} km/h." if media else None
    if _tem(q, "gps"):
        return ("O GPS ficou sem atualizar em algum trecho (mesma coordenada andando por mais de 10 min)."
                if painel.get("gps_sem_atualizar") else "Não foi detectado GPS sem atualizar.")
    if _tem(q, "alerta", "furto", "bateria", "panico"):
        alertas = [e for e in painel.get("eventos") or [] if e["tipo"] == "alerta"]
        if not alertas:
            return "Não houve alertas nesta planilha."
        tipos = sorted({e["descricao"].capitalize() for e in alertas})
        return f"Foram {len(alertas)} alerta(s): " + ", ".join(tipos) + "."
    return None


def _relacionada(pergunta: str) -> bool:
    q = _norm(pergunta)
    return pergunta_relacionada(pergunta) or _tem(q, "km", "pico", "maxima", "media", "gps", "alerta", "ignicao", "motor",
                                                   "cd", "matriz", "onde", "rodou", "andou", "parou", "furto")


def responder(pergunta: str, painel: dict, regs, agente=None) -> dict:
    """Retorna {"resposta": str, "origem": "dados"|"ia"}."""
    if not _relacionada(pergunta):
        return {"resposta": FORA_DO_ESCOPO, "origem": "dados"}
    local = resposta_local(pergunta, painel)
    if agente is not None and getattr(agente, "enabled", False) and getattr(agente, "configured", False):
        try:
            metricas = analisar_conducao(regs)
            texto = agente.responder_chat_conducao(pergunta, metricas)
            if texto and not texto.startswith("IA indisponível"):
                return {"resposta": texto, "origem": "ia"}
        except Exception as erro:
            print(f"[Perguntas] IA indisponível: {erro}")
    if local:
        return {"resposta": local, "origem": "dados"}
    try:
        return {"resposta": responder_com_dados(pergunta, analisar_conducao(regs)), "origem": "dados"}
    except Exception:
        return {"resposta": "Não há dados suficientes na planilha para responder a isso.", "origem": "dados"}


def recomendacoes_ia(painel: dict, regs, agente) -> list[str] | None:
    """Sugestões da IA (até 4). None quando a IA está desligada ou falhou."""
    if agente is None or not getattr(agente, "enabled", False) or not getattr(agente, "configured", False):
        return None
    try:
        agente.reset_request_state()
        sugestoes = agente.gerar_recomendacoes_conducao(analisar_conducao(regs))
        return None if agente.last_error else sugestoes
    except Exception as erro:
        print(f"[Perguntas] Recomendações da IA indisponíveis: {erro}")
        return None
