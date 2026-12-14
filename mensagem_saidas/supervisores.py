"""Mensagem de saída dos supervisores (spec 2026-11-30): só a saída do local onde
passou a noite, "residência" salvo hotel/pousada, nomes vindos do vínculo."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from geo import haversine_metros
from mensagem_saidas.confianca import Confianca, confianca_linha
from mensagem_saidas.constantes import VEL_PARADO_KMH
from mensagem_saidas.locais import Local, normalizar_nome_poi
from mensagem_saidas.paradas import Parada, detectar_paradas
from mensagem_saidas.regras import HORA_CORTE, _descricao, _hora, lugar_da_linha
from mensagem_saidas.unidades import formatar_nome_ss

ORIGEM_EM_MOVIMENTO_MIN = 20   # carro já andando no início: origem = 1ª parada com pelo menos isto
_HOSPEDAGEM = re.compile(r"\b(HOTEL|POUSADA|ALOJAMENTO|PENSAO|APART|HOSTEL|MOTEL)\b")
ALERTA_SEM_SAIDA = "Sem registro da saída nesta planilha: confira na plataforma e edite a linha."
LONGE_DE_CASA_M = 3000          # origem a mais disto da residência conhecida = fora de casa
RAIO_POI_RESIDENCIA_M = 300     # registro com POI "Residência ..." até esta distância ensina onde fica a casa
INICIO_TARDIO_MIN = 10          # planilha da placa começa até isto antes da saída: horário pode estar atrasado


def residencias_da_planilha(df: pd.DataFrame) -> dict[str, dict]:
    """Onde fica a residência de cada placa, pelos registros no POI "Residência ..." da SS:
    cidade/UF sempre; latitude/longitude quando a planilha traz coordenadas."""
    if df.empty or "poi_ss" not in df:
        return {}
    nomes = df["poi_ss"].map(lambda v: normalizar_nome_poi(v) if isinstance(v, str) else "")
    dist = pd.to_numeric(df["poi_ss_dist_m"], errors="coerce") if "poi_ss_dist_m" in df else pd.Series(float("nan"), index=df.index)
    parado = pd.to_numeric(df["velocidade_kmh"], errors="coerce") <= VEL_PARADO_KMH
    em_casa = df[nomes.str.startswith("RESIDENCIA") & (dist.isna() | (dist <= RAIO_POI_RESIDENCIA_M)) & parado]
    res = {}
    for placa, g in em_casa.groupby("placa"):
        poi = nomes[g.index]
        g = g[poi == poi.mode().iloc[0]]   # a residência onde mais ficou parado (não a de outra pessoa no caminho)
        com_coord = g[g["lat"].notna() & g["lon"].notna()] if "lat" in g else g.iloc[0:0]
        res[placa] = {"lat": float(com_coord["lat"].median()) if not com_coord.empty else None,
                      "lon": float(com_coord["lon"].median()) if not com_coord.empty else None,
                      "cidade": str(g["cidade"].mode().iloc[0]) if g["cidade"].notna().any() else "",
                      "uf": str(g["uf"].mode().iloc[0]) if g["uf"].notna().any() else ""}
    return res


_TEXTO_HOTEL = re.compile(r"(?:[Ee]st[áa]\s+n[oa]|[Ss]a[ií]da\s+d[oa])\s+(.+?)\s+em\s+(.+?)\s+([A-Z]{2})\b")


def extrair_hotel(texto: str) -> tuple[str, str] | None:
    """De uma linha editada ("Está no Mirante do Lago Hotel em Pimenta MG."), o par (hotel, cidade)."""
    m = _TEXTO_HOTEL.search(texto or "")
    if not m or not _HOSPEDAGEM.search(normalizar_nome_poi(m.group(1))):
        return None
    return " ".join(m.group(1).split()), " ".join(m.group(2).split())


def _chave_cidade(cidade: str) -> str:
    return normalizar_nome_poi(cidade)


def _fora_de_casa(p: Parada, casa: dict | None) -> bool:
    if normalizar_nome_poi(p.poi_ss or "").startswith("RESIDENCIA"):
        return False
    if not casa:
        return False
    if p.lat is not None and p.lon is not None and casa.get("lat") is not None and casa.get("lon") is not None:
        return haversine_metros(p.lat, p.lon, casa["lat"], casa["lon"]) > LONGE_DE_CASA_M
    if casa.get("cidade") and p.cidade:
        return normalizar_nome_poi(casa["cidade"]) != normalizar_nome_poi(p.cidade)
    return False


@dataclass
class ResultadoSupervisores:
    data_mensagem: date | None
    linhas: dict[str, str] = field(default_factory=dict)   # placa -> texto após "PLACA Nome: "
    nomes: dict[str, str] = field(default_factory=dict)
    alertas: dict[str, str] = field(default_factory=dict)
    residencias: dict[str, dict] = field(default_factory=dict)   # aprendidas nesta planilha
    confianca: dict[str, Confianca] = field(default_factory=dict)  # placa -> confiança da linha (fuzzy)
    explicacoes: dict[str, list[str]] = field(default_factory=dict)  # placa -> "por que esta linha"
    sem_registros: list[str] = field(default_factory=list)
    aviso_periodo: str | None = None
    lugares: dict[str, str] = field(default_factory=dict)        # placa -> célula do lugar de que a linha fala

    @property
    def texto(self) -> str:
        return montar_texto_supervisores(self.data_mensagem, self.linhas, self.nomes) if self.data_mensagem else ""


def montar_texto_supervisores(data: date, linhas: dict[str, str], nomes: dict[str, str], edicoes: dict[str, str] | None = None) -> str:
    edicoes = edicoes or {}
    corpo = "\n\n".join(f"{placa} {nomes.get(placa, '')}".strip() + f": {edicoes.get(placa, texto).strip()}"
                        for placa, texto in linhas.items())
    return f"*Horário de saída dos Supervisores {data:%d/%m/%Y}*\n\n{corpo}"


def _mesmo_lugar(a: dict, b: dict) -> bool:
    return (normalizar_nome_poi(a.get("poi_ss")) == normalizar_nome_poi(b.get("poi_ss"))
            or normalizar_nome_poi(a.get("endereco")) == normalizar_nome_poi(b.get("endereco")))


def _parado(r: dict) -> bool:
    return r["velocidade_kmh"] <= VEL_PARADO_KMH


def remover_saltos_isolados(regs: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Um único registro parado em outro lugar, sem movimento antes nem confirmação depois
    (o seguinte volta ao lugar anterior ou não existe), é tratado como salto de GPS: sai do
    cálculo e vira aviso. Dois registros seguidos no lugar novo continuam contando como saída."""
    linhas = regs.sort_values("data_hora").to_dict("records")
    manter, saltos = [], []
    for i, atual in enumerate(linhas):
        anterior = manter[-1] if manter else None
        seguinte = linhas[i + 1] if i + 1 < len(linhas) else None
        if (anterior is not None and _parado(anterior) and _parado(atual) and not _mesmo_lugar(anterior, atual)
                and (seguinte is None or (_parado(seguinte) and _mesmo_lugar(seguinte, anterior)))):
            saltos.append(atual)
            continue
        manter.append(atual)
    return pd.DataFrame(manter, columns=regs.columns), saltos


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


def montar_mensagem_supervisores(df: pd.DataFrame, vinculos: dict[str, str], locais: list[Local],
                                 residencias: dict[str, dict] | None = None,
                                 hoteis: dict[tuple[str, str], str] | None = None) -> ResultadoSupervisores:
    if df.empty:
        return ResultadoSupervisores(data_mensagem=None, aviso_periodo="A planilha não tem registros.")
    data_msg = df["data_hora"].max().date()
    df = df[df["data_hora"] >= datetime.combine(data_msg - timedelta(days=1), HORA_CORTE)]
    res = ResultadoSupervisores(data_mensagem=data_msg, residencias=residencias_da_planilha(df))
    hoteis_lembrados = {(placa, _chave_cidade(cidade)): nome for (placa, cidade), nome in (hoteis or {}).items()}
    casas = dict(residencias or {})
    for placa, nova in res.residencias.items():   # a planilha de hoje completa/atualiza o que já se sabia
        antiga = casas.get(placa) or {}
        casas[placa] = {**antiga, **{k: v for k, v in nova.items() if v not in (None, "")}}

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
            res.alertas[placa] = "Sem registros nesta planilha: confira a última posição na plataforma."
            continue
        regs_originais = regs
        regs, saltos = remover_saltos_isolados(regs)
        origem = _origem(regs, locais)
        res.lugares[placa] = lugar_da_linha(origem, regs)
        if origem is None:
            res.linhas[placa] = "Em trânsito."
            res.alertas[placa] = ALERTA_SEM_SAIDA
            continue
        hotel = _hospedagem(origem)
        casa = casas.get(placa)
        fora = not hotel and _fora_de_casa(origem, casa)
        cidade = f"{origem.cidade} {origem.uf}".strip()
        lembrado = hoteis_lembrados.get((placa, _chave_cidade(origem.cidade))) if fora and origem.cidade else None
        if lembrado:
            hotel = f"{lembrado} em {cidade}"
        if origem.saida is None:
            if hotel:
                res.linhas[placa] = f"Está no {hotel}."
            elif fora:
                res.linhas[placa] = f"Está em {cidade}." if cidade else "Está fora da residência."
            else:
                res.linhas[placa] = "Está na residência."
        else:
            hora = _hora(origem.saida, data_msg)
            if hotel:
                res.linhas[placa] = f"Saída do {hotel} as {hora}."
            elif fora:
                res.linhas[placa] = f"Saída de {cidade} as {hora}." if cidade else f"Saída as {hora}."
            else:
                res.linhas[placa] = f"Saída da residência as {hora}."
            primeiro = regs["data_hora"].min()
            inicio_planilha = df["data_hora"].min()
            if (origem.saida - primeiro) <= timedelta(minutes=INICIO_TARDIO_MIN) and (primeiro - inicio_planilha) > timedelta(hours=1):
                res.alertas[placa] = (f"A planilha desta placa só começa às {primeiro:%H:%M}: a saída pode ter sido antes. "
                                      "Confira na plataforma.")
        if saltos and placa not in res.alertas:
            s0 = saltos[-1]
            onde = formatar_nome_ss(s0["poi_ss"]) if isinstance(s0.get("poi_ss"), str) and s0["poi_ss"] else "outro lugar"
            res.alertas[placa] = (f"Às {s0['data_hora']:%H:%M} apareceu uma única vez em {onde}, sem registro de movimento "
                                  "(pode ser falha do GPS). Se o carro saiu, edite a linha.")
        if lembrado:
            res.alertas[placa] = "Fora da residência: hotel lembrado de uma edição anterior nesta cidade. Confira."
        elif fora:
            onde = f" (a residência fica em {casa['cidade']})" if casa.get("cidade") else ""
            res.alertas[placa] = (f"Fora da residência{onde}. Se estiver em hotel, edite a linha com o nome dele.")
        porque = [f"Passou a noite em: {_descricao(origem)}."]
        if lembrado:
            porque.append(f"Fora da residência e com hotel lembrado nesta cidade: {lembrado}.")
        elif hotel:
            porque.append("O nome do POI é de hotel/pousada.")
        elif fora:
            porque.append(f"Longe da residência conhecida ({casa.get('cidade') or 'outra cidade'}): mostra a cidade.")
        else:
            porque.append("Tratado como residência" + (" (POI de residência)." if normalizar_nome_poi(origem.poi_ss or "").startswith("RESIDENCIA")
                                                       else " (sem residência conhecida longe dali)."))
        porque.append(f"Saída às {origem.saida:%H:%M:%S}: primeiro registro acima de 3 km/h." if origem.saida
                      else "Não voltou a andar até o fim da planilha.")
        for s0 in saltos:
            porque.append(f"Ignorado: registro único às {s0['data_hora']:%H:%M} em outro lugar, sem movimento (salto de GPS).")
        res.explicacoes[placa] = porque
        conf = confianca_linha(regs_originais, origem.saida, df["data_hora"].max())
        res.confianca[placa] = conf
        if conf.confira and placa not in res.alertas:
            res.alertas[placa] = "Confira: " + "; ".join(conf.motivos) + "."
    return res
