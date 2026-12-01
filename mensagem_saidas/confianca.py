"""Confiança de cada linha da mensagem (0 a 1), por lógica fuzzy.

Como no SIGNAL LOST, a confiança só usa o que foi percebido: quanto a planilha da
placa mostra antes da saída, o maior buraco sem registro perto dela, quantos
registros existem e há quanto tempo veio o último. Abaixo de LIMITE_CONFIRA a linha
ganha a etiqueta "Confira" com o motivo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

import pandas as pd

from fuzzy import E, NAO, OU, Regra, Sistema, Variavel, termos_padrao_saida, trap, tri

LIMITE_CONFIRA = 0.5
JANELA_LACUNA = timedelta(minutes=20)   # registros espaçados logo DEPOIS da saída deixam o horário incerto

_SISTEMA = Sistema(
    entradas=[
        # minutos entre o 1º registro da placa e a saída (sem saída: tempo coberto pela planilha)
        Variavel("folga_min", 0, 600, {"curta": trap(0, 0, 4, 12), "media": tri(8, 30, 60), "longa": trap(40, 90, 600, 600)}),
        # maior intervalo entre registros nos 20 min depois da saída (andando, a SS registra a cada ~1 min)
        Variavel("lacuna_min", 0, 600, {"pequena": trap(0, 0, 3, 10), "media": tri(6, 20, 45), "grande": trap(30, 60, 600, 600)}),
        Variavel("registros", 0, 2000, {"poucos": trap(0, 0, 2, 5), "alguns": tri(3, 10, 25), "muitos": trap(15, 30, 2000, 2000)}),
        # minutos entre o último registro da placa e o fim da planilha
        Variavel("ultimo_min", 0, 1440, {"recente": trap(0, 0, 130, 180), "medio": tri(150, 240, 360), "antigo": trap(300, 420, 1440, 1440)}),
    ],
    saidas=[Variavel("confianca", 0, 1, termos_padrao_saida())],
    regras=[
        Regra(("folga_min", "curta"), "confianca", "baixa", "folga"),
        Regra(("lacuna_min", "grande"), "confianca", "baixa", "lacuna"),
        Regra(("registros", "poucos"), "confianca", "baixa", "registros"),
        Regra(("ultimo_min", "antigo"), "confianca", "baixa", "ultimo"),
        Regra(("lacuna_min", "media"), "confianca", "media", "lacuna"),
        Regra(("ultimo_min", "medio"), "confianca", "media", "ultimo"),
        Regra(E(("folga_min", "media"), ("lacuna_min", "pequena"), NAO(("registros", "poucos"))), "confianca", "alta", ""),
        Regra(E(("folga_min", "longa"), ("lacuna_min", "pequena"), ("ultimo_min", "recente"), NAO(("registros", "poucos"))), "confianca", "alta", ""),
        Regra(E(("registros", "muitos"), ("lacuna_min", "pequena"), OU(("folga_min", "media"), ("folga_min", "longa"))), "confianca", "alta", ""),
        Regra(E(("registros", "alguns"), ("ultimo_min", "recente"), OU(("folga_min", "media"), ("folga_min", "longa"))), "confianca", "alta", ""),
    ],
)


@dataclass
class Confianca:
    valor: float
    motivos: list[str] = field(default_factory=list)

    @property
    def confira(self) -> bool:
        return self.valor < LIMITE_CONFIRA


def _min(td: timedelta) -> float:
    return max(0.0, td.total_seconds() / 60)


def _hm(minutos: float) -> str:
    m = int(round(minutos))
    return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m} min"


def confianca_linha(regs: pd.DataFrame, saida: datetime | None, fim_planilha: datetime) -> Confianca:
    """regs: registros da placa (já no período da mensagem); saida: horário de saída usado na linha."""
    if regs.empty:
        return Confianca(0.0, ["sem registros desta placa na planilha"])
    horas = regs["data_hora"].sort_values().reset_index(drop=True)
    primeiro, ultimo = horas.iloc[0], horas.iloc[-1]
    referencia = saida or ultimo
    folga = _min(referencia - primeiro)
    if saida is not None:
        # parado e desligado a SS registra a cada 1–2 h (normal); o que gera dúvida é andar sem registro
        depois = horas[(horas >= saida) & (horas <= saida + JANELA_LACUNA)]
        lacuna = _min(depois.diff().max()) if len(depois) > 1 else _min(JANELA_LACUNA)
    else:
        lacuna = 0.0
    ultimo_min = _min(fim_planilha - ultimo)
    entradas = {"folga_min": folga if saida is not None else max(folga, 120), "lacuna_min": lacuna,
                "registros": len(horas), "ultimo_min": ultimo_min}
    r = _SISTEMA.avaliar(entradas)
    textos = {
        "folga": f"a planilha desta placa começa só {_hm(folga)} antes da saída" if saida is not None else "poucos dados antes deste momento",
        "lacuna": f"registros espaçados logo depois da saída (até {_hm(lacuna)} sem registro andando)",
        "registros": f"só {len(horas)} registro(s) desta placa",
        "ultimo": f"último registro há {_hm(ultimo_min)}",
    }
    valor = round(r.valores["confianca"], 3)
    motivos = [textos[m] for m in r.motivos("confianca", ("baixa", "media"))] if valor < LIMITE_CONFIRA else []
    return Confianca(valor, motivos)
