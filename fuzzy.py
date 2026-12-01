"""Lógica fuzzy Mamdani pura e determinística (inspirada na IA do SIGNAL LOST).

Pipeline: fuzzificação → regras (E = min, OU = max, NÃO = 1 − μ) → implicação
por min → agregação por max → centroide em 101 pontos. Sem regra ativa, a saída
fica no meio do universo. Nada aleatório: os mesmos dados dão sempre a mesma
resposta, e cada resultado vem com as regras que mais pesaram (para explicar).

Uso:
    sistema = Sistema(
        entradas=[Variavel("folga", 0, 240, {"curta": trap(0, 0, 5, 15), ...})],
        saidas=[Variavel("confianca", 0, 1, {...})],
        regras=[Regra(("folga", "curta"), "confianca", "baixa", "a planilha começa perto da saída")],
    )
    r = sistema.avaliar({"folga": 3})
    r.valores["confianca"], r.motivos("confianca", ("baixa",))
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Union

Pertinencia = Callable[[float], float]


def trap(a: float, b: float, c: float, d: float) -> Pertinencia:
    """Trapézio: sobe de a até b, fica em 1 até c, desce até d."""
    def mu(x: float) -> float:
        if x < a or x > d:
            return 0.0
        if b <= x <= c:
            return 1.0
        if x < b:
            return (x - a) / (b - a) if b > a else 1.0
        return (d - x) / (d - c) if d > c else 1.0
    return mu


def tri(a: float, b: float, c: float) -> Pertinencia:
    """Triângulo com pico em b."""
    return trap(a, b, b, c)


@dataclass(frozen=True)
class Variavel:
    nome: str
    minimo: float
    maximo: float
    termos: dict[str, Pertinencia]

    def fuzzificar(self, valor: float) -> dict[str, float]:
        x = min(max(float(valor), self.minimo), self.maximo)
        return {termo: mu(x) for termo, mu in self.termos.items()}


# Antecedente: ("variavel", "termo") | ("e", a, b, ...) | ("ou", a, b, ...) | ("nao", a)
Antecedente = Union[tuple, list]


def E(*partes) -> tuple:
    return ("e", *partes)


def OU(*partes) -> tuple:
    return ("ou", *partes)


def NAO(parte) -> tuple:
    return ("nao", parte)


@dataclass(frozen=True)
class Regra:
    se: Antecedente
    saida: str
    termo: str
    motivo: str = ""


def _grau(ante: Antecedente, graus: dict[str, dict[str, float]]) -> float:
    op = ante[0]
    if op == "e":
        return min(_grau(p, graus) for p in ante[1:])
    if op == "ou":
        return max(_grau(p, graus) for p in ante[1:])
    if op == "nao":
        return 1.0 - _grau(ante[1], graus)
    variavel, termo = ante
    return graus[variavel][termo]


@dataclass
class Resultado:
    valores: dict[str, float]
    ativacoes: list[tuple[Regra, float]] = field(default_factory=list)

    def motivos(self, saida: str, termos: tuple[str, ...], minimo: float = 0.25) -> list[str]:
        """Motivos das regras que levaram a saída para os termos pedidos, da mais forte para a mais fraca."""
        vistos, lista = set(), []
        for regra, grau in sorted(self.ativacoes, key=lambda rg: -rg[1]):
            if regra.saida == saida and regra.termo in termos and grau >= minimo and regra.motivo and regra.motivo not in vistos:
                vistos.add(regra.motivo)
                lista.append(regra.motivo)
        return lista


class Sistema:
    PONTOS = 101

    def __init__(self, entradas: list[Variavel], saidas: list[Variavel], regras: list[Regra]):
        self.entradas = {v.nome: v for v in entradas}
        self.saidas = {v.nome: v for v in saidas}
        self.regras = list(regras)
        for r in self.regras:
            if r.saida not in self.saidas or r.termo not in self.saidas[r.saida].termos:
                raise ValueError(f"Regra com saída desconhecida: {r.saida}/{r.termo}")

    def avaliar(self, valores: dict[str, float]) -> Resultado:
        faltando = set(self.entradas) - set(valores)
        if faltando:
            raise ValueError(f"Faltam entradas: {', '.join(sorted(faltando))}")
        graus = {nome: var.fuzzificar(valores[nome]) for nome, var in self.entradas.items()}
        ativacoes = [(r, _grau(r.se, graus)) for r in self.regras]
        saida_valores = {}
        for nome, var in self.saidas.items():
            # corte de cada termo = maior ativação entre as regras que apontam para ele
            corte = {t: 0.0 for t in var.termos}
            for regra, grau in ativacoes:
                if regra.saida == nome:
                    corte[regra.termo] = max(corte[regra.termo], grau)
            passo = (var.maximo - var.minimo) / (self.PONTOS - 1)
            num = den = 0.0
            for i in range(self.PONTOS):
                x = var.minimo + i * passo
                mu = max(min(corte[t], f(x)) for t, f in var.termos.items())
                num += x * mu
                den += mu
            saida_valores[nome] = num / den if den > 0 else (var.minimo + var.maximo) / 2
        return Resultado(saida_valores, ativacoes)


def termos_padrao_saida() -> dict[str, Pertinencia]:
    """Saída 0–1 com baixa/media/alta (mesmas formas do SIGNAL LOST)."""
    return {"baixa": trap(0, 0, .15, .5), "media": tri(.25, .5, .75), "alta": trap(.5, .85, 1, 1)}
