"""Aprender com as correções: compara, no Histórico, a linha que o sistema gerou com a
que foi enviada e encontra as trocas que se repetem (ex.: "Cecoti CD Ptm" → "CD de
Patos"). Uma troca só é repetida sozinha na mesma placa e no mesmo lugar em que você
a fez, e só se for o seu costume ali (2 dias ou mais e 75 % das vezes). Mudança de
situação da linha nunca é repetida: vira um "Confira".

Como no SIGNAL LOST, o sistema só aprende com o que foi observado (as suas edições)
e nunca inventa nem experimenta ao acaso: ele sugere, você decide.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

MIN_DIAS = 2                    # correção feita em pelo menos 2 dias diferentes...
CONFIANCA_MIN = 0.75            # ...e em pelo menos 75 % das vezes (contando as vezes em que você deixou como estava)
_HORA = re.compile(r"^\d{1,2}:\d{2}$")
_TOKEN = re.compile(r"\d{1,2}:\d{2}|[\wÀ-ÿ'-]+|[^\s\w]", re.UNICODE)
_PALAVRAS_VAZIAS = {"de", "da", "do", "das", "dos", "na", "no", "em", "as", "às", "e", "a", "o", "ao", "para", "com"}


@dataclass
class Evidencia:
    data: object
    placa: str
    lugar: str | None
    corrigiu: bool                  # True: você trocou; False: o texto apareceu e você deixou (ou desfez a troca)


@dataclass
class Sugestao:
    antes: str
    depois: str
    dias: set = field(default_factory=set)
    exemplos: list = field(default_factory=list)   # (data, tipo, placa)
    placas: set = field(default_factory=set)
    evidencias: list = field(default_factory=list)  # [Evidencia]
    onde: list = field(default_factory=list)        # lugares onde já vale: [{"placa", "lugar", "corrigiu", "manteve", "confianca"}]

    @property
    def so_da_placa(self) -> str | None:
        placas = {o["placa"] for o in self.onde}
        return next(iter(placas)) if len(placas) == 1 else None

    @property
    def chave(self) -> str:
        return f"{_norm(self.antes)}→{_norm(self.depois)}"

    @property
    def regra(self) -> str:
        return f"Substitua '{self.antes}' por '{self.depois}'"

    def placar(self, placa: str, lugar: str | None) -> tuple[int, int, float]:
        """(dias em que corrigiu, dias em que deixou, confiança) com esta placa neste lugar."""
        from mensagem_saidas.habitos import mesmo_lugar
        if not lugar:
            return 0, 0, 0.0
        aqui = [e for e in self.evidencias if e.placa == placa and mesmo_lugar(e.lugar, lugar)]
        corrigiu = {e.data for e in aqui if e.corrigiu}
        manteve = {e.data for e in aqui if not e.corrigiu} - corrigiu
        return len(corrigiu), len(manteve), (len(corrigiu) + 1) / (len(corrigiu) + len(manteve) + 2)

    def vale(self, placa: str, lugar: str | None) -> bool:
        c, _m, conf = self.placar(placa, lugar)
        return c >= MIN_DIAS and conf >= CONFIANCA_MIN


@dataclass
class Aviso:
    """Você mudou a SITUAÇÃO da linha (ex.: "Está na residência" → "Sem registro"): isso depende do dia,
    então nunca é trocado sozinho; só pede para conferir quando a placa está de novo no mesmo lugar."""
    placa: str
    lugar: str
    data: object
    gerada: str
    enviada: str


@dataclass
class Resumo:
    linhas_editadas: int = 0
    linhas_total: int = 0
    tipos: dict = field(default_factory=lambda: defaultdict(int))   # horário, nome/local, reescrita...
    sugestoes: list = field(default_factory=list)
    avisos: list = field(default_factory=list)


def situacao(texto: str) -> str:
    """Situação que a linha descreve: saiu / parado em / sem registro / em trânsito / outra."""
    t = _norm(texto)
    if "sem registro" in t:
        return "sem registro"
    if t.startswith("saida") or t.startswith("saiu"):
        return "saiu"
    if t.startswith("esta "):
        return "parado"
    if "transito" in t:
        return "em trânsito"
    return "outra"


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return " ".join(t.split())


def _tokens(texto: str) -> list[str]:
    return _TOKEN.findall(texto or "")


def _juntar(tokens: list[str]) -> str:
    texto = " ".join(tokens)
    return re.sub(r"\s+([.,;:!?)])", r"\1", texto).strip()


def _util(trecho: str) -> bool:
    """Troca que vale virar regra: tem conteúdo de verdade (não é só "do"→"da" nem pontuação)."""
    palavras = [w for w in re.findall(r"[\wÀ-ÿ]+", trecho) if _norm(w) not in _PALAVRAS_VAZIAS]
    return bool(palavras) and len(trecho) >= 4


def trocas(gerada: str, enviada: str) -> tuple[list[tuple[str, str]], str]:
    """Trocas de trechos entre a linha gerada e a enviada + o tipo de correção."""
    a, b = _tokens(gerada), _tokens(enviada)
    sm = SequenceMatcher(a=[_norm(t) for t in a], b=[_norm(t) for t in b], autojunk=False)
    ops = [op for op in sm.get_opcodes()]
    # junta trechos alterados separados por até 2 palavras iguais ("Cecoti [CD] Ptm" → "CD de Patos")
    grupos, atual = [], None
    for k, (op, i1, i2, j1, j2) in enumerate(ops):
        if op != "equal":
            atual = [i1, i2, j1, j2] if atual is None else [atual[0], i2, atual[2], j2]
            continue
        curta = (i2 - i1) <= 2 and 0 < k < len(ops) - 1 and not any(_HORA.match(t) for t in a[i1:i2])
        if atual is not None and not curta:
            grupos.append(atual)
            atual = None
    if atual is not None:
        grupos.append(atual)
    pares, so_hora = [], True
    for i1, i2, j1, j2 in grupos:
        trecho_a, trecho_b = a[i1:i2], b[j1:j2]
        if not all(_HORA.match(t) for t in trecho_a + trecho_b if t not in ".,;:"):
            so_hora = False
        antes = _juntar([t for t in trecho_a if t not in ".,;:"])
        depois = _juntar([t for t in trecho_b if t not in ".,;:"])
        if antes and depois and not (_HORA.match(antes) and _HORA.match(depois)):
            pares.append((antes, depois))
    if so_hora:
        tipo = "horário"
    elif sm.ratio() < 0.35:
        tipo = "linha reescrita"
    elif len(b) > len(a) + 3:
        tipo = "informação acrescentada"
    elif len(a) > len(b) + 3:
        tipo = "informação retirada"
    else:
        tipo = "nome de local / texto"
    return pares, tipo


def analisar(historicos: list[tuple[str, dict]], ignoradas: set[str] | None = None) -> Resumo:
    """historicos: [(tipo, registro do banco.listar_historico)]. Retorna estatísticas, correções e avisos.

    Uma troca de texto só é repetida na MESMA placa e no MESMO lugar (~500 m) em que você a fez, quando
    você corrigiu assim em 2 dias ou mais e em pelo menos 75 % das vezes em que o texto apareceu ali
    (as vezes em que deixou como estava contam contra: estimativa de Laplace, (corrigiu+1)/(total+2)).
    Mudança de situação ("Está na residência" → "Sem registro") nunca é trocada sozinha: vira aviso.
    As trocas que o próprio sistema fez não contam como prova nova (senão ele se reforça sozinho)."""
    ignoradas = ignoradas or set()
    resumo = Resumo()
    vistas: dict[str, Sugestao] = {}
    linhas_dia = []            # (data, placa, lugar, mostrada, enviada)
    for tipo, reg in historicos:
        resumo.linhas_total += len(reg["linhas"])
        originais = reg.get("originais") or {}
        lugares = reg.get("lugares") or {}
        for placa, mostrada in reg["linhas"].items():
            enviada = reg["edicoes"].get(placa, mostrada)
            lugar = lugares.get(placa)
            linhas_dia.append((reg["data"], placa, lugar, mostrada, enviada))
            original = originais.get(placa)
            if original and _norm(original) != _norm(mostrada):        # o sistema trocou sozinho
                for antes, depois in trocas(original, mostrada)[0]:
                    if _norm(antes) in _norm(enviada) and _norm(depois) not in _norm(enviada):   # você desfez
                        s = vistas.setdefault(f"{_norm(antes)}→{_norm(depois)}", Sugestao(antes, depois))
                        s.evidencias.append(Evidencia(reg["data"], placa, lugar, False))
            if _norm(mostrada) == _norm(enviada):
                continue
            resumo.linhas_editadas += 1
            pares, categoria = trocas(mostrada, enviada)
            resumo.tipos[categoria] += 1
            if situacao(mostrada) != situacao(enviada):
                if lugar:
                    resumo.avisos.append(Aviso(placa, lugar, reg["data"], mostrada, enviada))
                continue
            for antes, depois in pares:
                if not _util(antes) or _norm(antes) == _norm(depois):
                    continue
                s = vistas.setdefault(f"{_norm(antes)}→{_norm(depois)}", Sugestao(antes, depois))
                s.dias.add(reg["data"])
                s.placas.add(placa)
                s.evidencias.append(Evidencia(reg["data"], placa, lugar, True))
                if len(s.exemplos) < 3:
                    s.exemplos.append((reg["data"], tipo, placa))
    # as vezes em que o texto apareceu e você deixou como estava
    for s in vistas.values():
        a = _norm(s.antes)
        for data, placa, lugar, mostrada, enviada in linhas_dia:
            if a in _norm(mostrada) and a in _norm(enviada):
                s.evidencias.append(Evidencia(data, placa, lugar, False))
    for s in vistas.values():           # onde a troca já vale (placa + lugar), sem repetir lugares vizinhos
        for e in s.evidencias:
            if not e.corrigiu or not e.lugar or any(o["placa"] == e.placa and _vizinho(o["lugar"], e.lugar) for o in s.onde):
                continue
            c, m, conf = s.placar(e.placa, e.lugar)
            if c >= MIN_DIAS and conf >= CONFIANCA_MIN:
                s.onde.append({"placa": e.placa, "lugar": e.lugar, "corrigiu": c, "manteve": m, "confianca": conf})
    resumo.sugestoes = sorted((s for s in vistas.values() if s.onde and s.chave not in ignoradas),
                              key=lambda s: (-len(s.dias), s.antes))
    return resumo


def _vizinho(a, b) -> bool:
    from mensagem_saidas.habitos import mesmo_lugar
    return mesmo_lugar(a, b)


def aplicar_aprendidas(linhas: dict[str, str], aprendidas: list[Sugestao],
                       lugares: dict[str, str] | None = None) -> dict[str, list[str]]:
    """Aplica as correções aprendidas (no lugar), só na placa e no lugar em que você corrigiu.
    Retorna {placa: [explicações]}."""
    lugares = lugares or {}
    feitas: dict[str, list[str]] = {}
    for s in aprendidas:
        padrao = re.compile(re.escape(s.antes), re.IGNORECASE)
        for placa, linha in list(linhas.items()):
            if not s.vale(placa, lugares.get(placa)):
                continue
            nova = padrao.sub(lambda _m: s.depois, linha)
            if nova != linha:
                c, m, _ = s.placar(placa, lugares.get(placa))
                linhas[placa] = nova
                feitas.setdefault(placa, []).append(
                    f"Correção aprendida aplicada: \"{s.antes}\" → \"{s.depois}\" (com esta placa neste mesmo lugar você "
                    f"corrigiu assim em {c} dia(s)" + (f" e deixou como estava em {m}" if m else "") + ").")
    return feitas


def avisos_para(linhas: dict[str, str], avisos: list[Aviso], lugares: dict[str, str] | None = None) -> dict[str, str]:
    """{placa: texto} para as linhas cuja situação você já mudou com a placa neste mesmo lugar."""
    from mensagem_saidas.habitos import mesmo_lugar
    lugares = lugares or {}
    saida: dict[str, str] = {}
    for placa, linha in linhas.items():
        casos = [a for a in avisos if a.placa == placa and mesmo_lugar(a.lugar, lugares.get(placa))
                 and situacao(a.gerada) == situacao(linha)]
        if casos:
            ultimo = max(casos, key=lambda a: str(a.data))
            quando = ultimo.data.strftime("%d/%m") if hasattr(ultimo.data, "strftime") else str(ultimo.data)
            saida[placa] = (f"Em {quando} você trocou \"{ultimo.gerada}\" por \"{ultimo.enviada}\" com esta placa neste mesmo lugar"
                            + (f" ({len(casos)} vezes)" if len(casos) > 1 else "") + ". Confira se hoje é igual.")
    return saida
