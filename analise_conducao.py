import re
import unicodedata

import numpy as np
import pandas as pd


_ALIASES = {
    "timestamp": ["timestamp", "data_hora", "data", "date", "datetime"],
    "hora": ["hora", "horario", "time"],
    "velocidade": ["velocidade", "speed", "velocidade_kmh"],
    "evento": ["evento", "event"],
    "descricao": ["descricao", "description"],
    "categoria": ["categoria", "category"],
    "local": ["local", "endereco", "address", "location"],
    "poi": ["poi", "poi_ss", "ponto_de_interesse"],
    "ignicao": ["ignicao", "ignition"],
    "placa": ["placa", "plate", "veiculo"],
    "coordenadas": ["latitude_longitude", "latitude_longitude_", "coordenadas"],
    "latitude": ["latitude", "lat"],
    "longitude": ["longitude", "lon", "lng"],
    "limite": ["limite_velocidade", "velocidade_maxima_permitida", "speed_limit"],
    "faixa": ["faixa", "lane"],
    "tipo_direcao": ["tipo_de_direcao", "tipo_direcao", "direcao"],
}
POI_SHORT_STAY_THRESHOLD_SECONDS = 180


def _normalizar(valor):
    if pd.isna(valor):
        return ""
    texto = unicodedata.normalize("NFKD", str(valor))
    texto = "".join(caractere for caractere in texto if not unicodedata.combining(caractere))
    return re.sub(r"[^a-z0-9]+", "_", texto.lower()).strip("_")


def _localizar_coluna(df, conceito):
    aliases = set(_ALIASES.get(conceito, []))
    for coluna in df.columns:
        normalizada = _normalizar(coluna)
        if normalizada in aliases:
            return coluna
    return None


def _texto(valor):
    if pd.isna(valor):
        return ""
    texto = str(valor).strip()
    return "" if texto.lower() in {"nan", "none", "nat", "não informado", "nao informado", "sem poi", "-"} else texto


def _numero(valor):
    if pd.isna(valor):
        return np.nan
    if isinstance(valor, (int, float, np.number)):
        return float(valor)
    texto = str(valor).strip().lower().replace(",", ".")
    encontrado = re.search(r"-?\d+(?:\.\d+)?", texto)
    return float(encontrado.group()) if encontrado else np.nan


def _timestamps(df):
    coluna_data = _localizar_coluna(df, "timestamp")
    coluna_hora = _localizar_coluna(df, "hora")
    if coluna_data is None:
        return pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")

    datas = df[coluna_data]
    if coluna_hora is not None and _normalizar(coluna_data) in {"data", "date"}:
        valores = datas.map(_texto) + " " + df[coluna_hora].map(_texto)
        return pd.to_datetime(valores, dayfirst=True, format="mixed", errors="coerce")
    return pd.to_datetime(datas, dayfirst=True, format="mixed", errors="coerce")


def _evento_tipo(texto):
    normalizado = _normalizar(texto)
    if "inicio_de_viagem" in normalizado:
        return "inicio_viagem"
    if "fim_de_viagem" in normalizado:
        return "fim_viagem"
    if "ignicao_ligada" in normalizado or "ignicao_on" in normalizado:
        return "ignicao_ligada"
    if "ignicao_desligada" in normalizado or "ignicao_off" in normalizado:
        return "ignicao_desligada"
    if "excesso_velocidade" in normalizado or "excesso_de_velocidade" in normalizado:
        return "excesso"
    if "faixa_amarela" in normalizado:
        return "faixa_amarela"
    if "tempo_de_tolerancia" in normalizado or "excede_o_tempo_de_tol" in normalizado:
        return "tempo_tolerancia"
    return ""


def _ignicao(valor):
    normalizado = _normalizar(valor)
    if normalizado in {"ligada", "ligado", "on", "1", "true", "sim", "ignicao_ligada"}:
        return True
    if normalizado in {"desligada", "desligado", "off", "0", "false", "nao", "ignicao_desligada"}:
        return False
    return None


def _coordenada(valor):
    texto = _texto(valor)
    numeros = re.findall(r"-?\d+(?:[.,]\d+)?", texto)
    if len(numeros) < 2:
        return None
    try:
        latitude, longitude = (float(item.replace(",", ".")) for item in numeros[:2])
    except ValueError:
        return None
    if -90 <= latitude <= 90 and -180 <= longitude <= 180:
        return latitude, longitude
    return None


def _formatar_duracao(segundos):
    if segundos is None or pd.isna(segundos):
        return None
    total_minutos = max(0, round(float(segundos) / 60))
    horas, minutos = divmod(total_minutos, 60)
    return f"{horas}h {minutos:02d}min" if horas else f"{minutos}min"


def _limite_explicito(textos, df):
    coluna = _localizar_coluna(df, "limite")
    if coluna is not None:
        valores = pd.to_numeric(df[coluna], errors="coerce").dropna()
        if not valores.empty:
            return float(valores.iloc[0])
    padrao = re.compile(
        r"(?:limite(?:\s+de)?(?:\s+velocidade)?|velocidade\s+maxima\s+permitida)"
        r"\s*(?:de|:|=)?\s*(\d{2,3})(?:\s*km\s*/?\s*h)?",
        re.IGNORECASE,
    )
    for texto in textos:
        resultado = padrao.search(_texto(texto))
        if resultado:
            return float(resultado.group(1))
    return None


def analisar_conducao(df):
    """Calcula métricas de condução sem inferir informações ausentes na planilha."""
    resultado = {
        "campos_disponiveis": [],
        "registros": 0,
        "total_registros": 0,
        "registros_sem_horario": 0,
        "mudancas_faixa": 0,
        "velocidade_media": None,
        "velocidade_media_movimento": None,
        "velocidade_media_geral": None,
        "velocidade_maxima": None,
        "eventos": [],
        "rastreios_agrupados": 0,
        "faixas": [],
        "tipos_direcao": [],
        "recomendacoes": [],
        "velocidade_series": [],
        "pico_velocidade": {},
        "resumo_viagem": None,
        "viagens": [],
        "tempos": None,
        "excessos": None,
        "eventos_principais": [],
        "distribuicao_velocidade": [],
        "visitas_poi": [],
        "visitas_poi_por_data": [],
        "limiar_poi_curta_segundos": POI_SHORT_STAY_THRESHOLD_SECONDS,
        "trajeto_mapa": [],
        "coordenadas_disponiveis": False,
        "limite_velocidade": None,
        "comparativo_placas": [],
        "avisos": [],
    }
    if df is None or df.empty:
        return resultado

    coluna_velocidade = _localizar_coluna(df, "velocidade")
    if coluna_velocidade is None:
        raise ValueError("Não foram encontradas colunas telemáticas de condução na planilha.")

    colunas = {
        nome: _localizar_coluna(df, nome)
        for nome in ("evento", "descricao", "categoria", "local", "poi", "ignicao", "placa")
    }
    coordenadas_coluna = _localizar_coluna(df, "coordenadas")
    latitude_coluna = _localizar_coluna(df, "latitude")
    longitude_coluna = _localizar_coluna(df, "longitude")
    timestamps = _timestamps(df)

    base = pd.DataFrame(index=df.index)
    base["timestamp"] = timestamps
    base["velocidade"] = df[coluna_velocidade].map(_numero)
    base["evento_texto"] = ""
    for nome in ("evento", "descricao", "categoria"):
        coluna = colunas[nome]
        if coluna is not None:
            valores = df[coluna].map(_texto)
            base["evento_texto"] = base["evento_texto"] + " " + valores
    base["tipo_evento"] = base["evento_texto"].map(_evento_tipo)
    base["local"] = df[colunas["local"]].map(_texto) if colunas["local"] else ""
    base["poi"] = df[colunas["poi"]].map(_texto) if colunas["poi"] else ""

    if colunas["ignicao"] is not None:
        base["ignicao"] = df[colunas["ignicao"]].map(_ignicao)
    else:
        base["ignicao"] = None
    base.loc[base["tipo_evento"] == "ignicao_ligada", "ignicao"] = True
    base.loc[base["tipo_evento"] == "ignicao_desligada", "ignicao"] = False

    if coordenadas_coluna is not None:
        coords = df[coordenadas_coluna].map(_coordenada)
    elif latitude_coluna is not None and longitude_coluna is not None:
        coords = pd.Series(
            [
                _coordenada(f"{lat} {lon}")
                for lat, lon in zip(df[latitude_coluna], df[longitude_coluna])
            ],
            index=df.index,
        )
    else:
        coords = pd.Series(None, index=df.index)
    base["coordenadas"] = coords
    if timestamps.notna().any():
        base = base.sort_values("timestamp", na_position="last")
    base = base.reset_index(drop=True)
    base["ignicao"] = base["ignicao"].ffill()
    resultado["total_registros"] = len(base)
    resultado["registros"] = int(base["velocidade"].notna().sum())
    resultado["registros_sem_horario"] = (
        int((base["timestamp"].isna() & base["velocidade"].notna()).sum())
        if timestamps.notna().any()
        else int(base["velocidade"].notna().sum())
    )

    resultado["campos_disponiveis"].append("velocidade")
    if timestamps.notna().any():
        resultado["campos_disponiveis"].append("data e hora")
    if any(colunas[nome] is not None for nome in ("evento", "descricao", "categoria")):
        resultado["campos_disponiveis"].append("eventos")
    if colunas["poi"] is not None:
        resultado["campos_disponiveis"].append("poi")
    if base["coordenadas"].notna().any():
        resultado["campos_disponiveis"].append("coordenadas")

    coluna_faixa = _localizar_coluna(df, "faixa")
    if coluna_faixa is not None:
        faixas = df[coluna_faixa].dropna().astype(str).value_counts()
        resultado["faixas"] = [{"label": str(label), "value": int(valor)} for label, valor in faixas.items()]
        resultado["campos_disponiveis"].append("faixa")
        resultado["mudancas_faixa"] = int(
            (df[coluna_faixa].dropna().reset_index(drop=True).ne(
                df[coluna_faixa].dropna().reset_index(drop=True).shift()
            )).sum()
        ) - (1 if len(df[coluna_faixa].dropna()) else 0)

    coluna_tipo_direcao = _localizar_coluna(df, "tipo_direcao")
    if coluna_tipo_direcao is not None:
        tipos = df[coluna_tipo_direcao].dropna().astype(str).value_counts()
        resultado["tipos_direcao"] = [{"label": str(label), "value": int(valor)} for label, valor in tipos.items()]
        resultado["campos_disponiveis"].append("tipo de direção")

    velocidades = base["velocidade"].dropna()
    if not velocidades.empty:
        em_movimento = velocidades[velocidades > 0]
        media_movimento = float(em_movimento.mean()) if not em_movimento.empty else None
        resultado["velocidade_media"] = media_movimento
        resultado["velocidade_media_movimento"] = media_movimento
        resultado["velocidade_media_geral"] = float(velocidades.mean())
        resultado["velocidade_maxima"] = float(velocidades.max())
        linha_pico = base.loc[base["velocidade"].idxmax()]
        pico = {
            "label": linha_pico["timestamp"].strftime("%H:%M") if pd.notna(linha_pico["timestamp"]) else "",
            "value": float(linha_pico["velocidade"]),
        }
        if pd.notna(linha_pico["timestamp"]):
            pico["timestamp"] = linha_pico["timestamp"].strftime("%d/%m/%Y %H:%M:%S")
        if isinstance(linha_pico["coordenadas"], tuple):
            pico["latitude"], pico["longitude"] = linha_pico["coordenadas"]
        resultado["pico_velocidade"] = pico

    evento_rows = base[(base["tipo_evento"] != "") & base["timestamp"].notna()]
    eventos_principais = []
    for indice, linha in evento_rows.iterrows():
        tipo = linha["tipo_evento"]
        label = {
            "inicio_viagem": "Início da viagem",
            "fim_viagem": "Fim da viagem",
            "ignicao_ligada": "Ignição ligada",
            "ignicao_desligada": "Ignição desligada",
            "excesso": "Excesso de velocidade",
            "faixa_amarela": "Faixa amarela",
            "tempo_tolerancia": "Tempo de tolerância excedido",
        }[tipo]
        eventos_principais.append(
            {
                "tipo": tipo,
                "rotulo": label,
                "timestamp_ms": int(linha["timestamp"].timestamp() * 1000),
                "horario": linha["timestamp"].strftime("%d/%m/%Y %H:%M:%S"),
                "velocidade": float(linha["velocidade"]) if pd.notna(linha["velocidade"]) else None,
                "local": linha["local"],
                "poi": linha["poi"],
            }
        )
    resultado["eventos_principais"] = eventos_principais

    inicios = base[(base["tipo_evento"] == "inicio_viagem") & base["timestamp"].notna()]
    fins_disponiveis = base[(base["tipo_evento"] == "fim_viagem") & base["timestamp"].notna()]
    indices_fins_usados = set()
    for _, inicio in inicios.iterrows():
        fins_posteriores = fins_disponiveis[
            (fins_disponiveis["timestamp"] >= inicio["timestamp"])
            & ~fins_disponiveis.index.isin(indices_fins_usados)
        ]
        if fins_posteriores.empty:
            continue
        fim = fins_posteriores.iloc[0]
        indices_fins_usados.add(fins_posteriores.index[0])
        resultado["viagens"].append(
            {
                "inicio": inicio["timestamp"].strftime("%d/%m/%Y %H:%M:%S"),
                "fim": fim["timestamp"].strftime("%d/%m/%Y %H:%M:%S"),
                "duracao": _formatar_duracao((fim["timestamp"] - inicio["timestamp"]).total_seconds()),
                "local_partida": inicio["poi"] or inicio["local"] or None,
                "local_chegada": fim["poi"] or fim["local"] or None,
            }
        )
    if resultado["viagens"]:
        resultado["resumo_viagem"] = resultado["viagens"][0]

    if timestamps.notna().any():
        deltas = base["timestamp"].shift(-1) - base["timestamp"]
        segundos = deltas.dt.total_seconds()
        intervalos_validos = (segundos > 0) & (segundos <= 300)
        intervalos = segundos.where(intervalos_validos, 0).fillna(0)
        com_velocidade = base["velocidade"].notna()
        movimento = com_velocidade & (base["velocidade"] > 0)
        parado = com_velocidade & (base["velocidade"] <= 0)
        tempo_movimento = float(intervalos[movimento].sum())
        tempo_parado = float(intervalos[parado].sum())
        ignicao_ligada = base["ignicao"].eq(True)
        ignicao_conhecida = base["ignicao"].notna().any()
        tempo_parado_ignicao = float(intervalos[parado & ignicao_ligada].sum())
        if intervalos_validos.any():
            resultado["tempos"] = {
                "movimento_segundos": tempo_movimento,
                "parado_segundos": tempo_parado,
                "parado_ignicao_segundos": tempo_parado_ignicao if ignicao_conhecida else None,
                "movimento": _formatar_duracao(tempo_movimento),
                "parado": _formatar_duracao(tempo_parado),
                "parado_ignicao": _formatar_duracao(tempo_parado_ignicao) if ignicao_conhecida else None,
            }
    else:
        intervalos = pd.Series(0.0, index=base.index)

    tem_coluna_evento = any(colunas[nome] is not None for nome in ("evento", "descricao", "categoria"))
    linhas_excesso = base[base["tipo_evento"] == "excesso"]
    limite_textos = []
    for nome in ("evento", "descricao", "categoria"):
        if colunas[nome] is not None:
            limite_textos.extend(df[colunas[nome]].map(_texto).tolist())
    limite = _limite_explicito(limite_textos, df)
    resultado["limite_velocidade"] = limite
    if tem_coluna_evento:
        velocidades_excesso = linhas_excesso["velocidade"].dropna()
        intervalos_excesso = intervalos.loc[linhas_excesso.index]
        duracao_excesso = (
            float(intervalos_excesso.sum())
            if not linhas_excesso.empty and intervalos_excesso.gt(0).any()
            else 0.0 if linhas_excesso.empty
            else None
        )
        resultado["excessos"] = {
            "quantidade": len(linhas_excesso),
            "velocidade_pico": float(velocidades_excesso.max()) if not velocidades_excesso.empty else None,
            "duracao": _formatar_duracao(duracao_excesso),
            "duracao_segundos": duracao_excesso,
            "locais": list(dict.fromkeys(linhas_excesso["poi"].where(linhas_excesso["poi"] != "", linhas_excesso["local"]).tolist()))[:10],
            "episodios": [],
        }
        episodios = []
        episodio = []
        for indice, linha in linhas_excesso.iterrows():
            timestamp = linha["timestamp"]
            if episodio and (timestamp - episodio[-1]["timestamp"]).total_seconds() > 300:
                episodios.append(episodio)
                episodio = []
            episodio.append(
                {
                    "timestamp": timestamp,
                    "linha": linha,
                    "intervalo_segundos": float(intervalos.loc[indice]),
                }
            )
        if episodio:
            episodios.append(episodio)
        for grupo in episodios:
            linhas_grupo = [item["linha"] for item in grupo]
            locais = list(dict.fromkeys(
                str(linha["poi"] or linha["local"]).strip()
                for linha in linhas_grupo
                if str(linha["poi"] or linha["local"]).strip()
            ))
            velocidades_grupo = [float(linha["velocidade"]) for linha in linhas_grupo if pd.notna(linha["velocidade"])]
            pico = max(velocidades_grupo) if velocidades_grupo else None
            inicio = grupo[0]["timestamp"]
            fim = grupo[-1]["timestamp"]
            duracao_segundos = sum(item["intervalo_segundos"] for item in grupo)
            resultado["excessos"]["episodios"].append(
                {
                    "inicio": inicio.strftime("%d/%m/%Y %H:%M"),
                    "fim": fim.strftime("%d/%m/%Y %H:%M"),
                    "duracao": _formatar_duracao(duracao_segundos),
                    "duracao_segundos": duracao_segundos,
                    "pico": pico,
                    "eventos": len(grupo),
                    "local_principal": locais[0] if locais else "",
                    "locais": locais,
                }
            )

    if colunas["evento"] is not None:
        textos_eventos = df[colunas["evento"]].map(_texto)
        textos_eventos = textos_eventos[textos_eventos != ""]
        contagem_eventos = textos_eventos.value_counts()
        resultado["rastreios_agrupados"] = int(
            sum(valor for label, valor in contagem_eventos.items() if "tracking" in _normalizar(str(label)))
        )
        resultado["eventos"] = [
            {"label": str(label), "value": int(valor)}
            for label, valor in contagem_eventos.items()
            if "tracking" not in _normalizar(str(label))
        ]
    # Legacy telematics fields (for example "Frenagem Brusca") are kept in the
    # same event summary so existing reports remain useful.
    for coluna in df.columns:
        nome = _normalizar(coluna)
        if any(chave in nome for chave in ("frenagem", "aceleracao", "curva", "cinto")):
            valores = df[coluna].map(_normalizar)
            quantidade = int(valores.isin({"true", "1", "sim", "sim_"}).sum())
            if quantidade:
                resultado["eventos"].append({"label": str(coluna).capitalize(), "value": quantidade})
                resultado["campos_disponiveis"].append("eventos de condução")
                if "frenagem" in nome:
                    resultado["recomendacoes"] = ["Avaliar os registros de frenagens bruscas."]

    faixas = [
        ("0 km/h", lambda valor: valor == 0),
        ("1–60 km/h", lambda valor: 0 < valor <= 60),
        ("61–80 km/h", lambda valor: 60 < valor <= 80),
        ("81–100 km/h", lambda valor: 80 < valor <= 100),
        ("101–120 km/h", lambda valor: 100 < valor <= 120),
        ("Acima de 120 km/h", lambda valor: valor > 120),
    ]
    total_velocidades = len(velocidades)
    resultado["distribuicao_velocidade"] = [
        {
            "faixa": nome,
            "registros": int(sum(condicao(valor) for valor in velocidades)),
            "percentual": float(sum(condicao(valor) for valor in velocidades) / total_velocidades * 100)
            if total_velocidades else 0.0,
        }
        for nome, condicao in faixas
    ]

    if colunas["poi"] is not None and timestamps.notna().any():
        grupos_poi = base["poi"].ne(base["poi"].shift()).cumsum()
        registros_poi = base[(base["poi"] != "") & base["timestamp"].notna()]
        for _, grupo in registros_poi.groupby(grupos_poi.loc[registros_poi.index]):
            primeiro, ultimo = grupo.iloc[0], grupo.iloc[-1]
            visita = {
                "nome": primeiro["poi"],
                "data": primeiro["timestamp"].strftime("%d/%m/%Y"),
                "entrada": primeiro["timestamp"].strftime("%H:%M"),
                "saida": ultimo["timestamp"].strftime("%H:%M"),
                "saida_data": ultimo["timestamp"].strftime("%d/%m/%Y"),
                "permanencia": _formatar_duracao((ultimo["timestamp"] - primeiro["timestamp"]).total_seconds()),
                "permanencia_segundos": float((ultimo["timestamp"] - primeiro["timestamp"]).total_seconds()),
            }
            resultado["visitas_poi"].append(visita)
            if not resultado["visitas_poi_por_data"] or resultado["visitas_poi_por_data"][-1]["data"] != visita["data"]:
                resultado["visitas_poi_por_data"].append({"data": visita["data"], "visitas": []})
            resultado["visitas_poi_por_data"][-1]["visitas"].append(visita)

    registros_grafico = base[base["velocidade"].notna()].copy().reset_index(drop=True)
    if timestamps.notna().any():
        registros_grafico = registros_grafico[registros_grafico["timestamp"].notna()].reset_index(drop=True)
    if not registros_grafico.empty:
        indices = set(np.linspace(0, len(registros_grafico) - 1, min(1000, len(registros_grafico)), dtype=int))
        indice_pico = int(registros_grafico["velocidade"].idxmax())
        if indice_pico not in indices and len(indices) >= 1000:
            indices.remove(min(indices, key=lambda indice: abs(indice - indice_pico)))
        indices.add(indice_pico)
        event_times = set(evento_rows["timestamp"].tolist())
        indices.update(
            registros_grafico.index[registros_grafico["timestamp"].isin(event_times)].tolist()
        )
        for indice in sorted(i for i in indices if 0 <= i < len(registros_grafico)):
            linha = registros_grafico.loc[indice]
            coord = linha["coordenadas"]
            horario = linha["timestamp"].strftime("%d/%m/%Y %H:%M:%S") if pd.notna(linha["timestamp"]) else ""
            ponto = {
                "label": linha["timestamp"].strftime("%H:%M") if pd.notna(linha["timestamp"]) else str(indice + 1),
                "value": float(linha["velocidade"]),
                "horario": horario,
                "timestamp": horario,
                "timestamp_ms": int(linha["timestamp"].timestamp() * 1000) if pd.notna(linha["timestamp"]) else None,
                "velocidade": float(linha["velocidade"]),
                "local": linha["local"],
                "poi": linha["poi"],
                "evento": linha["tipo_evento"],
            }
            if isinstance(coord, tuple):
                ponto["latitude"], ponto["longitude"] = coord
            resultado["velocidade_series"].append(ponto)

    com_coordenadas = base[base["coordenadas"].notna()]
    if timestamps.notna().any():
        com_coordenadas = com_coordenadas[com_coordenadas["timestamp"].notna()]
    resultado["coordenadas_disponiveis"] = not com_coordenadas.empty
    com_coordenadas_velocidade = com_coordenadas[com_coordenadas["velocidade"].notna()]
    if not com_coordenadas_velocidade.empty:
        amostras = com_coordenadas_velocidade.iloc[
            np.linspace(0, len(com_coordenadas_velocidade) - 1, min(500, len(com_coordenadas_velocidade)), dtype=int)
        ]
        resultado["trajeto_mapa"] = [
            {
                "latitude": float(linha["coordenadas"][0]),
                "longitude": float(linha["coordenadas"][1]),
                "velocidade": float(linha["velocidade"]),
            }
            for _, linha in amostras.iterrows()
        ]

    if resultado["limite_velocidade"] is not None and not registros_grafico.empty:
        resultado["avisos"].append("A linha de limite usa o valor explícito presente na planilha.")
    resultado["comparativo_placas"] = comparar_placas(df)
    if resultado["excessos"] and resultado["excessos"]["quantidade"]:
        episodios_count = len(resultado["excessos"]["episodios"])
        resultado["recomendacoes"].append(
            f"{resultado['excessos']['quantidade']} registros de excesso estão agrupados em {episodios_count} episódio(s); "
            f"pico durante os excessos: {resultado['excessos']['velocidade_pico']:.0f} km/h."
            if resultado["excessos"]["velocidade_pico"] is not None
            else f"{episodios_count} episódio(s) de excesso foram identificados."
        )
    if resultado["tempos"] and resultado["tempos"]["parado_ignicao"]:
        resultado["recomendacoes"].append(
            f"Tempo estimado parado com ignição ligada: {resultado['tempos']['parado_ignicao']}."
        )
    percentual_acima_80 = sum(item["percentual"] for item in resultado["distribuicao_velocidade"][3:])
    if percentual_acima_80 >= 30:
        resultado["recomendacoes"].append(
            f"{percentual_acima_80:.1f}% dos registros de velocidade ficaram acima de 80 km/h."
        )
    if not resultado["recomendacoes"]:
        resultado["recomendacoes"] = ["Sem dados suficientes para destacar melhorias locais."]
    return resultado


def comparar_placas(df):
    coluna_placa = _localizar_coluna(df, "placa") if df is not None else None
    if coluna_placa is None:
        return []
    placas = df[coluna_placa].dropna().astype(str).str.strip()
    placas = placas[placas != ""].unique()
    if len(placas) < 2:
        return []
    base = _preparar_base_comparativo(df)
    grupos = {
        placa: grupo
        for placa, grupo in base.groupby("placa", sort=False)
    }
    comparativo = []
    for placa in placas:
        metricas = _metricas_comparativo(grupos[placa])
        comparativo.append(
            {
                "placa": placa,
                "excessos": metricas["excessos"],
                "parado_ignicao": metricas["parado_ignicao"],
                "parado_ignicao_segundos": metricas["parado_ignicao_segundos"],
                "velocidade_maxima": metricas.get("velocidade_maxima"),
            }
        )
    return comparativo


def _preparar_base_comparativo(df):
    coluna_velocidade = _localizar_coluna(df, "velocidade")
    if coluna_velocidade is None:
        raise ValueError("Não foram encontradas colunas telemáticas de condução na planilha.")
    colunas = {
        nome: _localizar_coluna(df, nome)
        for nome in ("evento", "descricao", "categoria", "ignicao", "placa")
    }
    base = pd.DataFrame(index=df.index)
    base["timestamp"] = _timestamps(df)
    base["velocidade"] = df[coluna_velocidade].map(_numero)
    if colunas["placa"] is not None:
        base["placa"] = df[colunas["placa"]].astype(str).str.strip()
    base["evento_texto"] = ""
    for nome in ("evento", "descricao", "categoria"):
        coluna = colunas[nome]
        if coluna is not None:
            base["evento_texto"] += " " + df[coluna].map(_texto)
    base["tipo_evento"] = base["evento_texto"].map(_evento_tipo)
    base["tem_coluna_evento"] = any(
        colunas[nome] is not None for nome in ("evento", "descricao", "categoria")
    )
    if colunas["ignicao"] is not None:
        base["ignicao"] = df[colunas["ignicao"]].map(_ignicao)
    else:
        base["ignicao"] = None
    base.loc[base["tipo_evento"] == "ignicao_ligada", "ignicao"] = True
    base.loc[base["tipo_evento"] == "ignicao_desligada", "ignicao"] = False
    return base


def _metricas_comparativo(base):
    if base["timestamp"].notna().any():
        base = base.sort_values("timestamp", na_position="last")
    base = base.reset_index(drop=True)
    base["ignicao"] = base["ignicao"].ffill()

    velocidades = base["velocidade"].dropna()
    velocidade_maxima = float(velocidades.max()) if not velocidades.empty else None
    tem_coluna_evento = bool(base["tem_coluna_evento"].iloc[0]) if not base.empty else False
    excessos = int((base["tipo_evento"] == "excesso").sum()) if tem_coluna_evento else None
    tempos = None
    if base["timestamp"].notna().any():
        segundos = (base["timestamp"].shift(-1) - base["timestamp"]).dt.total_seconds()
        intervalos_validos = (segundos > 0) & (segundos <= 300)
        if intervalos_validos.any():
            intervalos = segundos.where(intervalos_validos, 0).fillna(0)
            parada = base["velocidade"].notna() & (base["velocidade"] <= 0)
            ignicao_conhecida = base["ignicao"].notna().any()
            parado_ignicao = float(intervalos[parada & base["ignicao"].eq(True)].sum())
            tempos = (
                _formatar_duracao(parado_ignicao) if ignicao_conhecida else None,
                parado_ignicao if ignicao_conhecida else None,
            )
    return {
        "excessos": excessos,
        "parado_ignicao": tempos[0] if tempos else None,
        "parado_ignicao_segundos": tempos[1] if tempos else None,
        "velocidade_maxima": velocidade_maxima,
    }


def pergunta_relacionada(pergunta):
    termos = (
        "velocidade", "faixa", "direcao", "direção", "evento", "frenagem",
        "aceleracao", "aceleração", "viagem", "parada", "poi", "placa",
        "conducao", "condução", "registro", "parado", "movimento", "excesso",
    )
    normalizado = _normalizar(pergunta)
    return any(_normalizar(termo) in normalizado for termo in termos)


def responder_com_dados(pergunta, metricas):
    normalizado = _normalizar(pergunta)
    if "faixa" in normalizado:
        faixas = metricas.get("faixas") or []
        if faixas:
            mais_registrada = max(faixas, key=lambda item: item["value"])
            return f"A faixa mais registrada foi {mais_registrada['label']}."
        return "A planilha não contém dados de faixa."
    if "media" in normalizado or "média" in pergunta.lower():
        media = metricas.get("velocidade_media_movimento")
        if media is None:
            media = metricas.get("velocidade_media")
        return f"A média registrada foi {media:.1f} km/h." if media is not None else "Não há velocidades válidas para calcular a média."
    if "maxima" in normalizado or "máxima" in pergunta.lower() or "pico" in normalizado:
        maxima = metricas.get("velocidade_maxima")
        return f"A velocidade máxima registrada foi {maxima:.1f} km/h." if maxima is not None else "Não há velocidades válidas."
    tempos = metricas.get("tempos") or {}
    if "ignicao" in normalizado and "parado" in normalizado:
        duracao = tempos.get("parado_ignicao")
        return f"Tempo parado com ignição ligada: {duracao}." if duracao else "Não há dados suficientes de ignição e horário."
    if "parado" in normalizado or "parada" in normalizado:
        duracao = tempos.get("parado")
        return f"Tempo parado estimado: {duracao}." if duracao else "Não há horários interpretáveis para estimar o tempo parado."
    if "movimento" in normalizado:
        duracao = tempos.get("movimento")
        return f"Tempo em movimento estimado: {duracao}." if duracao else "Não há horários interpretáveis para estimar o tempo em movimento."
    if "excesso" in normalizado:
        excessos = metricas.get("excessos")
        if not excessos:
            return "A planilha não contém dados de eventos para identificar excessos."
        return f"Foram registrados {excessos['quantidade']} eventos de excesso de velocidade."
    return "Consulte os indicadores exibidos; não há dados suficientes para responder a esse detalhe."
