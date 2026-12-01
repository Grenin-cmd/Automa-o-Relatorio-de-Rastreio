"""Nível de atenção de cada veículo (0 a 1), por lógica fuzzy, a partir do painel da viagem.

Entradas (só o que a planilha mostra): pico de velocidade, minutos em excesso,
alertas de faixa por hora andando e minutos parado com motor ligado. Faixas
calibradas com as planilhas reais da SS (26/11, 27/11 e 01/12).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fuzzy import E, OU, Regra, Sistema, Variavel, termos_padrao_saida, trap, tri

_SISTEMA = Sistema(
    entradas=[
        Variavel("pico", 0, 200, {"normal": trap(0, 0, 98, 105), "alto": tri(98, 108, 118), "muito_alto": trap(112, 122, 200, 200)}),
        Variavel("excesso_min", 0, 600, {"pouco": trap(0, 0, 2, 5), "medio": tri(3, 10, 20), "muito": trap(15, 25, 600, 600)}),
        Variavel("faixas_h", 0, 200, {"poucas": trap(0, 0, 3, 8), "varias": tri(5, 12, 20), "muitas": trap(15, 25, 200, 200)}),
        Variavel("motor_min", 0, 600, {"pouco": trap(0, 0, 10, 20), "medio": tri(20, 35, 50), "muito": trap(35, 50, 600, 600)}),
    ],
    saidas=[Variavel("atencao", 0, 1, termos_padrao_saida())],
    regras=[
        Regra(("pico", "muito_alto"), "atencao", "alta", "pico"),
        Regra(E(("pico", "alto"), ("excesso_min", "muito")), "atencao", "alta", "excesso"),
        Regra(("excesso_min", "muito"), "atencao", "alta", "excesso"),
        Regra(("excesso_min", "medio"), "atencao", "media", "excesso"),
        Regra(("pico", "alto"), "atencao", "media", "pico"),
        Regra(E(("faixas_h", "muitas"), ("excesso_min", "muito")), "atencao", "alta", "faixas"),
        Regra(("faixas_h", "muitas"), "atencao", "media", "faixas"),
        Regra(("faixas_h", "varias"), "atencao", "media", "faixas"),
        Regra(("motor_min", "muito"), "atencao", "media", "motor"),
        Regra(E(("pico", "normal"), ("excesso_min", "pouco"), ("faixas_h", "poucas")), "atencao", "baixa", ""),
        Regra(E(("excesso_min", "pouco"), ("faixas_h", "poucas"), OU(("pico", "normal"), ("pico", "alto"))), "atencao", "baixa", ""),
    ],
)

LIMITE_MEDIA, LIMITE_ALTA = 0.45, 0.66


@dataclass
class Atencao:
    valor: float
    nivel: str                       # "baixa" | "média" | "alta"
    motivos: list[str] = field(default_factory=list)

    @property
    def classe(self) -> str:
        return {"alta": "alta", "média": "media"}.get(self.nivel, "baixa")


def _nivel(valor: float) -> str:
    return "alta" if valor >= LIMITE_ALTA else "média" if valor >= LIMITE_MEDIA else "baixa"


def _minutos(texto_ou_segundos) -> float:
    """'1h 05min' / '40min' → minutos."""
    if texto_ou_segundos is None:
        return 0.0
    if isinstance(texto_ou_segundos, (int, float)):
        return float(texto_ou_segundos) / 60
    import re
    h = re.search(r"(\d+)\s*h", str(texto_ou_segundos))
    m = re.search(r"(\d+)\s*min", str(texto_ou_segundos))
    return (int(h.group(1)) * 60 if h else 0) + (int(m.group(1)) if m else 0)


def avaliar(pico: float, excesso_min: float, faixas_h: float, motor_min: float, episodios: int = 0) -> Atencao:
    entradas = {"pico": pico or 0, "excesso_min": excesso_min or 0, "faixas_h": faixas_h or 0, "motor_min": motor_min or 0}
    r = _SISTEMA.avaliar(entradas)
    valor = r.valores["atencao"]
    textos = {
        "pico": f"pico de {pico:.0f} km/h",
        "excesso": f"{excesso_min:.0f} min em excesso de velocidade" + (f" ({episodios} episódio(s))" if episodios else ""),
        "faixas": f"{faixas_h:.0f} alertas de faixa por hora andando",
        "motor": f"{motor_min:.0f} min parado com motor ligado",
    }
    nivel = _nivel(valor)
    motivos = [textos[m] for m in r.motivos("atencao", ("media", "alta"))] if nivel != "baixa" else []
    return Atencao(round(valor, 3), nivel, motivos)


def atencao_do_painel(p: dict, parado_ignicao: str | None = None) -> Atencao:
    """Nível de atenção a partir de painel.painel_placa (serve para a frota e para a placa)."""
    if (p.get("mov_min") or 0) <= 0:
        return Atencao(0.0, "baixa", [])
    episodios_conducao = (p.get("conducao") or {}).get("episodios")
    if episodios_conducao:   # visão da placa: mesmos episódios da sub-aba Excessos
        excesso_min = sum((e.get("duracao_segundos") or 0) for e in episodios_conducao) / 60
    else:                    # frota: soma das durações dos eventos de excesso
        excesso_min = sum((e.get("duracao_s") or 0) for e in p.get("eventos") or [] if e.get("tipo") == "excesso") / 60
    horas = max((p.get("mov_min") or 0) / 60, 0.25)
    cont = p.get("contagens") or {}
    faixas_h = (cont.get("amarela", 0) + 2 * cont.get("vermelha", 0)) / horas
    motor = parado_ignicao if parado_ignicao is not None else (p.get("conducao") or {}).get("parado_ignicao")
    episodios = len((p.get("conducao") or {}).get("episodios") or [])   # só existe na visão da placa
    return avaliar(float((p.get("pico") or {}).get("velocidade") or 0), excesso_min, faixas_h, _minutos(motor), episodios)
