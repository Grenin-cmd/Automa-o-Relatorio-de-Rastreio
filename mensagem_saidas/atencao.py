"""Nível de atenção de cada veículo (0 a 100), por lógica fuzzy, a partir do painel da viagem.

Entradas (só o que a planilha mostra): pico de velocidade, minutos em excesso,
alertas de faixa por hora andando e minutos parado com motor ligado.

Cada fator tem o seu próprio sistema fuzzy Mamdani (normal → alto → muito → extremo,
virando gravidade baixa → média → alta → crítica). A nota final é a do fator mais grave
(o "OU" fuzzy, máximo) mais um acréscimo pequeno quando outros fatores também pesam.
Assim a nota é MONOTÔNICA (mais excesso nunca baixa a nota) e as placas graves ficam
diferentes entre si. Faixas calibradas com as planilhas reais da SS (26/11, 27/11, 01/12).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fuzzy import Regra, Sistema, Variavel, trap, tri

_GRAVIDADE = {"baixa": trap(0, 0, .1, .3), "media": tri(.2, .4, .6), "alta": tri(.5, .7, .9), "critica": trap(.75, .92, 1, 1)}


def _fator(nome: str, maximo: float, termos: dict, ate: str = "critica") -> Sistema:
    saidas = {"normal": "baixa", "alto": "media", "muito": "alta", "extremo": "critica"}
    regras = [Regra((nome, t), "gravidade", min(saidas[t], ate, key=list(_GRAVIDADE).index), nome) for t in termos]
    return Sistema([Variavel(nome, 0, maximo, termos)], [Variavel("gravidade", 0, 1, _GRAVIDADE)], regras)


_FATORES = {
    "pico": _fator("pico", 200, {"normal": trap(0, 0, 98, 104), "alto": tri(98, 106, 114),
                                 "muito": tri(108, 118, 128), "extremo": trap(122, 132, 200, 200)}),
    "excesso": _fator("excesso", 1440, {"normal": trap(0, 0, 3, 8), "alto": tri(4, 12, 25),
                                        "muito": tri(15, 35, 70), "extremo": trap(50, 100, 1440, 1440)}),
    "faixas": _fator("faixas", 300, {"normal": trap(0, 0, 4, 10), "alto": tri(6, 15, 25),
                                     "muito": tri(18, 30, 45), "extremo": trap(38, 60, 300, 300)}, ate="alta"),
    "motor": _fator("motor", 1440, {"normal": trap(0, 0, 15, 30), "alto": tri(20, 40, 60),
                                    "muito": trap(45, 80, 1440, 1440)}, ate="alta"),
}
# centroide com só "baixa" e com só "crítica": a escala vai de um ao outro (0 a 100 de verdade)
_MIN = _FATORES["pico"].avaliar({"pico": 0}).valores["gravidade"]
_MAX = _FATORES["pico"].avaliar({"pico": 200}).valores["gravidade"]

LIMITE_MEDIA, LIMITE_ALTA, LIMITE_CRITICA = 0.35, 0.6, 0.85


@dataclass
class Atencao:
    valor: float
    nivel: str                       # "baixa" | "média" | "alta" | "crítica"
    motivos: list[str] = field(default_factory=list)

    @property
    def classe(self) -> str:
        return {"crítica": "alta", "alta": "alta", "média": "media"}.get(self.nivel, "baixa")


def _nivel(valor: float) -> str:
    return ("crítica" if valor >= LIMITE_CRITICA else "alta" if valor >= LIMITE_ALTA
            else "média" if valor >= LIMITE_MEDIA else "baixa")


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


def gravidades(pico: float, excesso_min: float, faixas_h: float, motor_min: float) -> dict[str, float]:
    """Gravidade de cada fator, de 0 a 1."""
    valores = {"pico": pico or 0, "excesso": excesso_min or 0, "faixas": faixas_h or 0, "motor": motor_min or 0}
    return {nome: max(0.0, min(1.0, (sistema.avaliar({nome: valores[nome]}).valores["gravidade"] - _MIN) / (_MAX - _MIN)))
            for nome, sistema in _FATORES.items()}


def avaliar(pico: float, excesso_min: float, faixas_h: float, motor_min: float, episodios: int = 0,
            limite: float = 95) -> Atencao:
    """`limite`: 95 (carretas) ou 110 (carros dos supervisores). As faixas do pico são relativas ao limite."""
    g = gravidades(pico - (limite - 95), excesso_min, faixas_h, motor_min)
    ordem = sorted(g.values(), reverse=True)
    valor = min(1.0, ordem[0] + 0.15 * ordem[1] + 0.05 * ordem[2])
    textos = {
        "pico": f"pico de {pico:.0f} km/h",
        "excesso": f"{excesso_min:.0f} min em excesso de velocidade" + (f" ({episodios} episódio(s))" if episodios else ""),
        "faixas": f"{faixas_h:.0f} alertas de faixa por hora andando",
        "motor": f"{motor_min:.0f} min parado com motor ligado",
    }
    nivel = _nivel(valor)
    motivos = [textos[n] for n, v in sorted(g.items(), key=lambda kv: -kv[1]) if v >= 0.3] if nivel != "baixa" else []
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
    return avaliar(float((p.get("pico") or {}).get("velocidade") or 0), excesso_min, faixas_h, _minutos(motor), episodios,
                   limite=float(p.get("limite") or 95))
