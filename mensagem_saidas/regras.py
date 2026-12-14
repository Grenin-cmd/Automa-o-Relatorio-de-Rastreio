"""Regras da Mensagem do dia (spec v1 §6 e v2 §2): linhas por placa, situações,
números do topo e pontos sem POI."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import pandas as pd

from mensagem_saidas.confianca import Confianca, confianca_linha
from mensagem_saidas.constantes import MIN_CD_MIN, MIN_DESCONHECIDO_CONFERIR_MIN, MIN_POSTO_MIN
from mensagem_saidas.locais import Local
from mensagem_saidas.paradas import Parada, detectar_paradas

HORA_CORTE = time(21, 0)  # registros antes das 21:00 do dia anterior são descartados


@dataclass
class ResultadoMensagem:
    data_mensagem: date | None
    linhas: dict[str, str] = field(default_factory=dict)       # placa -> texto após "PLACA: "
    situacoes: dict[str, str] = field(default_factory=dict)    # placa -> "Saiu 05:41", "Parado"…
    pontos_sem_poi: list[Parada] = field(default_factory=list)
    aviso_periodo: str | None = None
    totais: dict[str, int] = field(default_factory=dict)
    confianca: dict[str, Confianca] = field(default_factory=dict)   # placa -> confiança da linha (fuzzy)
    explicacoes: dict[str, list[str]] = field(default_factory=dict)  # placa -> "por que esta linha"
    lugares: dict[str, str] = field(default_factory=dict)      # placa -> célula (~500 m) do lugar de que a linha fala

    @property
    def texto(self) -> str:
        return montar_texto(self.data_mensagem, self.linhas) if self.data_mensagem else ""


def montar_texto(data: date, linhas: dict[str, str], edicoes: dict[str, str] | None = None) -> str:
    edicoes = edicoes or {}
    corpo = "\n\n".join(f"{placa}: {edicoes.get(placa, texto).strip()}" for placa, texto in linhas.items())
    return f"*Horário de saída das Carretas {data:%d/%m/%Y}*\n\n{corpo}"


def _hora(dt: datetime, data_mensagem: date) -> str:
    texto = f"{dt:%H:%M}"
    dias = (data_mensagem - dt.date()).days
    if dias == 1:
        return f"{texto} de ontem"
    if dias > 1:
        return f"{texto} de {dt:%d/%m}"
    return texto


def _onde(p: Parada) -> tuple[str, str, str]:
    if p.local is not None:
        return p.local.art_de, p.local.art_em, p.local.nome_exibicao
    return "de", "em", f"{p.cidade} {p.uf}".strip() or "local não identificado"


def _entra_na_mensagem(p: Parada, local: Local) -> bool:
    if local.tipo == "MATRIZ":
        return True
    if local.tipo == "CD":
        return p.em_andamento or p.duracao_min >= MIN_CD_MIN
    if local.tipo in ("POSTO", "RESTAURANTE"):
        return p.duracao_min >= MIN_POSTO_MIN
    return False


_NOME_TIPO = {"MATRIZ": "Matriz", "CD": "CD", "POSTO": "posto", "RESTAURANTE": "restaurante", "CLIENTE": "cliente", "OUTRO": "outro"}


def _descricao(p: Parada) -> str:
    if p.local is not None:
        return f"{p.local.nome_exibicao} ({_NOME_TIPO.get(p.local.tipo, p.local.tipo.lower())}, da lista de locais)"
    if p.poi_ss:
        return f"POI da SS \"{p.poi_ss}\" (fora da lista de locais)"
    return f"sem POI, em {p.cidade} {p.uf}".strip()


def _motivo_fora(p: Parada) -> str:
    if p.local is None:
        return "só entram Matriz, CDs e postos/restaurantes da lista de locais"
    if p.local.tipo == "CD":
        return f"CD com só {p.duracao_min:.0f} min (mínimo {MIN_CD_MIN} min)"
    if p.local.tipo in ("POSTO", "RESTAURANTE"):
        return f"{_NOME_TIPO[p.local.tipo]} com só {p.duracao_min:.0f} min (mínimo {MIN_POSTO_MIN} min)"
    return f"tipo {_NOME_TIPO.get(p.local.tipo, p.local.tipo)} não entra na mensagem"


def explicar(paradas: list[Parada]) -> list[str]:
    """Como a linha foi montada, passo a passo (para o "Por que esta linha?")."""
    if not paradas:
        return ["Nenhuma parada encontrada: o veículo andou o tempo todo na planilha (por isso \"Em trânsito\")."]
    o = paradas[0]
    itens = [f"Passou a noite em: {_descricao(o)}, parado desde {o.chegada:%d/%m %H:%M}."]
    if o.saida is None:
        itens.append("Não voltou a andar até o fim da planilha (por isso \"Está ...\").")
    else:
        itens.append(f"Saída às {o.saida:%H:%M:%S}: primeiro registro acima de 3 km/h depois da parada.")
    for p in paradas[1:]:
        quando = f"{p.chegada:%H:%M}" + (f"–{p.saida:%H:%M}" if p.saida else " (ainda lá)")
        if p.local is not None and _entra_na_mensagem(p, p.local):
            itens.append(f"Entrou: {_descricao(p)}, {quando}, {p.duracao_min:.0f} min.")
        else:
            itens.append(f"Ficou de fora: {_descricao(p)}, {quando}, {p.duracao_min:.0f} min: {_motivo_fora(p)}.")
    if o.em_andamento_no_inicio:
        itens[0] = itens[0].replace("parado desde", "parado desde pelo menos").rstrip(".") + " (a planilha começa com ele já aí)."
    return itens


_ROTULO_TIPO = {"MATRIZ": "Na Matriz", "CD": "No CD", "POSTO": "No posto", "RESTAURANTE": "No restaurante"}


def _placa(regs: pd.DataFrame, locais: list[Local], data_msg: date) -> tuple[str, str, list[Parada], bool | None, datetime | None]:
    """(linha, situação, paradas sem POI, saiu?, horário da saída da origem) de um veículo."""
    linha, situacao, sem_poi, saiu, paradas = _placa_paradas(regs, locais, data_msg)
    return linha, situacao, sem_poi, saiu, (paradas[0].saida if paradas else None)


def lugar_da_linha(parada: Parada | None, regs: pd.DataFrame) -> str | None:
    """Célula do lugar de que a linha fala: a origem (de onde saiu / onde está) ou, sem parada, a última posição."""
    from mensagem_saidas.habitos import celula, celula_ponto
    if parada is not None:
        return celula(parada)
    if regs is None or regs.empty:
        return None
    u = regs.sort_values("data_hora").iloc[-1]
    return celula_ponto(u.get("lat"), u.get("lon"), u.get("cidade"), u.get("poi_ss"))


def _placa_paradas(regs: pd.DataFrame, locais: list[Local], data_msg: date):
    paradas = detectar_paradas(regs, locais)
    if not paradas:
        return "Em trânsito.", "Em trânsito", [], None, paradas

    sem_poi = [p for p in paradas if p.local is None and p.duracao_min >= MIN_DESCONHECIDO_CONFERIR_MIN]
    origem = paradas[0]
    de, em, nome = _onde(origem)
    if origem.saida is None:
        return f"Está {em} {nome}.", "Parado", sem_poi, False, paradas

    frases = [f"Saída {de} {nome} as {_hora(origem.saida, data_msg)}."]
    situacao = f"Saiu {_hora(origem.saida, data_msg)}"
    for p in paradas[1:]:
        if p.local is None or not _entra_na_mensagem(p, p.local):
            continue
        frase = f"Chegada {p.local.art_em} {p.local.nome_exibicao} as {_hora(p.chegada, data_msg)}"
        if p.saida is not None:
            frase += f" e saiu as {_hora(p.saida, data_msg)}"
            situacao = f"Saiu {_hora(p.saida, data_msg)}"
        else:
            situacao = f"{_ROTULO_TIPO.get(p.local.tipo, 'Chegou')} {_hora(p.chegada, data_msg)}"
        frases.append(frase + ".")
    return " ".join(frases), situacao, sem_poi, True, paradas


def montar_mensagem(df: pd.DataFrame, locais: list[Local]) -> ResultadoMensagem:
    if df.empty:
        return ResultadoMensagem(data_mensagem=None, aviso_periodo="A planilha não tem registros.")

    data_msg = df["data_hora"].max().date()
    corte = datetime.combine(data_msg - timedelta(days=1), HORA_CORTE)
    df = df[df["data_hora"] >= corte]
    inicio = df["data_hora"].min()
    aviso = None
    if inicio > corte + timedelta(minutes=30):
        aviso = (f"A planilha começa em {inicio:%d/%m} às {inicio:%H:%M}; saídas antes disso podem faltar "
                 "(o ideal é exportar a partir das 21:00 do dia anterior).")

    res = ResultadoMensagem(data_mensagem=data_msg, aviso_periodo=aviso)
    sairam = parados = 0
    for placa in sorted(df["placa"].unique()):
        regs = df[df["placa"] == placa]
        linha, situacao, sem_poi, saiu, paradas = _placa_paradas(regs, locais, data_msg)
        saida = paradas[0].saida if paradas else None
        res.lugares[placa] = lugar_da_linha(paradas[0] if paradas else None, regs)
        res.confianca[placa] = confianca_linha(regs, saida, df["data_hora"].max())
        res.explicacoes[placa] = explicar(detectar_paradas(regs, locais))
        res.linhas[placa] = linha
        res.situacoes[placa] = situacao
        res.pontos_sem_poi.extend(sem_poi)
        sairam += saiu is True
        parados += saiu is False
    res.totais = {"veiculos": len(res.linhas), "sairam": sairam, "parados": parados, "sem_poi": len(res.pontos_sem_poi)}
    return res
