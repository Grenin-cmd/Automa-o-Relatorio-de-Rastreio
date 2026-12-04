"""Aprender com as correções: compara, no Histórico, a linha que o sistema gerou com a
que foi enviada e encontra as trocas que se repetem (ex.: "Cecoti CD Ptm" → "CD de
Patos"). Uma troca vista em 2 dias ou mais vira sugestão de regra; aceita, ela é
aplicada sozinha nas próximas mensagens (Regras de texto, categoria "Mensagem do dia").

Como no SIGNAL LOST, o sistema só aprende com o que foi observado (as suas edições)
e nunca inventa nem experimenta ao acaso: ele sugere, você decide.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

MIN_DIAS = 2                    # troca vista em pelo menos 2 dias diferentes
_HORA = re.compile(r"^\d{1,2}:\d{2}$")
_TOKEN = re.compile(r"\d{1,2}:\d{2}|[\wÀ-ÿ'-]+|[^\s\w]", re.UNICODE)
_PALAVRAS_VAZIAS = {"de", "da", "do", "das", "dos", "na", "no", "em", "as", "às", "e", "a", "o", "ao", "para", "com"}


@dataclass
class Sugestao:
    antes: str
    depois: str
    dias: set = field(default_factory=set)
    exemplos: list = field(default_factory=list)   # (data, tipo, placa)
    placas: set = field(default_factory=set)

    @property
    def so_da_placa(self) -> str | None:
        """Troca vista numa placa só vale só para ela (ex.: nome da residência de um supervisor)."""
        return next(iter(self.placas)) if len(self.placas) == 1 else None

    @property
    def chave(self) -> str:
        return f"{_norm(self.antes)}→{_norm(self.depois)}"

    @property
    def regra(self) -> str:
        return f"Substitua '{self.antes}' por '{self.depois}'"


@dataclass
class Resumo:
    linhas_editadas: int = 0
    linhas_total: int = 0
    tipos: dict = field(default_factory=lambda: defaultdict(int))   # horário, nome/local, reescrita...
    sugestoes: list = field(default_factory=list)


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
    """historicos: [(tipo, registro do banco.listar_historico)]. Retorna estatísticas e sugestões."""
    ignoradas = ignoradas or set()
    resumo = Resumo()
    vistas: dict[str, Sugestao] = {}
    for tipo, reg in historicos:
        resumo.linhas_total += len(reg["linhas"])
        originais = reg.get("originais") or {}
        enviadas = dict(reg["edicoes"])
        for placa, original in originais.items():
            # correção aprendida aplicada e aceita (você não mexeu): continua contando como evidência
            if placa not in enviadas and placa in reg["linhas"]:
                enviadas[placa] = reg["linhas"][placa]
        for placa, enviada in enviadas.items():
            gerada = originais.get(placa) or reg["linhas"].get(placa)
            if gerada is None or _norm(gerada) == _norm(enviada):
                continue
            resumo.linhas_editadas += 1
            pares, categoria = trocas(gerada, enviada)
            resumo.tipos[categoria] += 1
            for antes, depois in pares:
                if not _util(antes) or _norm(antes) == _norm(depois):
                    continue
                s = vistas.setdefault(f"{_norm(antes)}→{_norm(depois)}", Sugestao(antes, depois))
                s.dias.add(reg["data"])
                s.placas.add(placa)
                if len(s.exemplos) < 3:
                    s.exemplos.append((reg["data"], tipo, placa))
    resumo.sugestoes = sorted((s for s in vistas.values() if len(s.dias) >= MIN_DIAS and s.chave not in ignoradas),
                              key=lambda s: (-len(s.dias), s.antes))
    return resumo


def aplicar_aprendidas(linhas: dict[str, str], aprendidas: list[Sugestao]) -> dict[str, list[str]]:
    """Aplica as correções aprendidas nas linhas (no lugar). Retorna {placa: [explicações]}."""
    feitas: dict[str, list[str]] = {}
    for s in aprendidas:
        padrao = re.compile(re.escape(s.antes), re.IGNORECASE)
        for placa, linha in list(linhas.items()):
            if s.so_da_placa and s.so_da_placa != placa:
                continue
            nova = padrao.sub(lambda _m: s.depois, linha)
            if nova != linha:
                linhas[placa] = nova
                feitas.setdefault(placa, []).append(
                    f"Correção aprendida aplicada: \"{s.antes}\" → \"{s.depois}\" (você corrigiu assim em {len(s.dias)} dias).")
    return feitas
