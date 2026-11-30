"""Mensagem de saída dos supervisores (spec 2026-11-30): só a saída do local onde
passou a noite, "residência" salvo hotel/pousada, nomes vindos do vínculo."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from mensagem_saidas.constantes import VEL_PARADO_KMH
from mensagem_saidas.locais import Local, normalizar_nome_poi
from mensagem_saidas.paradas import Parada, detectar_paradas
from mensagem_saidas.regras import HORA_CORTE, _hora
from mensagem_saidas.unidades import formatar_nome_ss

ORIGEM_EM_MOVIMENTO_MIN = 20   # carro já andando no início: origem = 1ª parada com pelo menos isto
_HOSPEDAGEM = re.compile(r"\b(HOTEL|POUSADA|ALOJAMENTO|PENSAO|APART|HOSTEL|MOTEL)\b")
ALERTA_SEM_SAIDA = "Sem registro da saída nesta planilha: confira na plataforma e edite a linha."


@dataclass
class ResultadoSupervisores:
    data_mensagem: date | None
    linhas: dict[str, str] = field(default_factory=dict)   # placa -> texto após "PLACA Nome: "
    nomes: dict[str, str] = field(default_factory=dict)
    alertas: dict[str, str] = field(default_factory=dict)
    sem_registros: list[str] = field(default_factory=list)
    aviso_periodo: str | None = None

    @property
    def texto(self) -> str:
        return montar_texto_supervisores(self.data_mensagem, self.linhas, self.nomes) if self.data_mensagem else ""


def montar_texto_supervisores(data: date, linhas: dict[str, str], nomes: dict[str, str], edicoes: dict[str, str] | None = None) -> str:
    edicoes = edicoes or {}
    corpo = "\n\n".join(f"{placa} {nomes.get(placa, '')}".strip() + f": {edicoes.get(placa, texto).strip()}"
                        for placa, texto in linhas.items())
    return f"*Horário de saída dos Supervisores {data:%d/%m/%Y}*\n\n{corpo}"


def _separar_mudancas_de_lugar(regs: pd.DataFrame) -> pd.DataFrame:
    """Planilhas esparsas (carro desligado): dois registros parados seguidos em POI e
    endereço diferentes significam que o carro saiu sem registro de movimento.
    Insere um registro de movimento no instante do primeiro registro no lugar novo."""
    linhas = regs.sort_values("data_hora").to_dict("records")
    novas = []
    for anterior, atual in zip([None] + linhas[:-1], linhas):
        if (anterior is not None
                and anterior["velocidade_kmh"] <= VEL_PARADO_KMH and atual["velocidade_kmh"] <= VEL_PARADO_KMH
                and normalizar_nome_poi(anterior.get("poi_ss")) != normalizar_nome_poi(atual.get("poi_ss"))
                and normalizar_nome_poi(anterior.get("endereco")) != normalizar_nome_poi(atual.get("endereco"))):
            novas.append({**atual, "velocidade_kmh": VEL_PARADO_KMH + 1.0, "data_hora": atual["data_hora"] - timedelta(seconds=1),
                          "evento": "MUDANÇA DE LUGAR SEM REGISTRO DE MOVIMENTO"})
        novas.append(atual)
    return pd.DataFrame(novas, columns=regs.columns)


def _origem(regs: pd.DataFrame, locais: list[Local]) -> Parada | None:
    paradas = detectar_paradas(_separar_mudancas_de_lugar(regs), locais)
    if not paradas:
        return None
    if paradas[0].em_andamento_no_inicio:
        return paradas[0]
    return next((p for p in paradas if p.duracao_min >= ORIGEM_EM_MOVIMENTO_MIN), None)


def _hospedagem(p: Parada) -> str | None:
    """Nome a mostrar se a origem for hotel/pousada; None se for (tratada como) residência."""
    nome = p.local.nome_exibicao if p.local else (p.poi_ss or "")
    if not _HOSPEDAGEM.search(normalizar_nome_poi(nome)):
        return None
    if p.local and p.local.id.startswith("u:"):
        return p.local.nome_exibicao
    cidade = f" em {p.cidade} {p.uf}".rstrip() if p.cidade else ""
    return formatar_nome_ss(p.poi_ss or nome) + cidade


def montar_mensagem_supervisores(df: pd.DataFrame, vinculos: dict[str, str], locais: list[Local]) -> ResultadoSupervisores:
    if df.empty:
        return ResultadoSupervisores(data_mensagem=None, aviso_periodo="A planilha não tem registros.")
    data_msg = df["data_hora"].max().date()
    df = df[df["data_hora"] >= datetime.combine(data_msg - timedelta(days=1), HORA_CORTE)]
    res = ResultadoSupervisores(data_mensagem=data_msg)

    # Ordem: a da planilha (alfabética); placas vinculadas sem registro entram na posição alfabética.
    na_planilha = list(dict.fromkeys(p for p in df["placa"] if p in vinculos))
    for placa in sorted(set(vinculos) - set(na_planilha)):
        pos = next((i for i, p in enumerate(na_planilha) if p > placa), len(na_planilha))
        na_planilha.insert(pos, placa)

    for placa in na_planilha:
        res.nomes[placa] = vinculos[placa]
        regs = df[df["placa"] == placa]
        if regs.empty:
            res.linhas[placa] = "Está na residência."
            res.sem_registros.append(placa)
            continue
        origem = _origem(regs, locais)
        if origem is None:
            res.linhas[placa] = "Em trânsito."
            res.alertas[placa] = ALERTA_SEM_SAIDA
            continue
        hotel = _hospedagem(origem)
        if origem.saida is None:
            res.linhas[placa] = f"Está no {hotel}." if hotel else "Está na residência."
        else:
            hora = _hora(origem.saida, data_msg)
            res.linhas[placa] = f"Saída do {hotel} as {hora}." if hotel else f"Saída da residência as {hora}."
    return res
