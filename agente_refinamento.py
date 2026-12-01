"""Regras de texto e resumos, sem IA generativa (100% local e determinístico).

A IA por API foi retirada: as cotas esgotavam e o resultado variava. Os textos
agora saem de regras escritas em Cadastros → Regras de IA (substitua/remova/
inclua) e de modelos de frase a partir dos números calculados.
"""
from __future__ import annotations

import json
import re
from typing import Any


def _extrair_texto_regra(regra: Any) -> str:
    """Extrai a string de descrição de uma regra."""
    if isinstance(regra, dict):
        valor = regra.get("descricao") or regra.get("regra") or regra.get("texto")
        if valor:
            return str(valor).strip()
        return str(regra).strip()

    if isinstance(regra, str):
        texto = regra.strip()
        if texto.startswith("{") and texto.endswith("}"):
            try:
                parsed = json.loads(texto)
                if isinstance(parsed, dict):
                    valor = parsed.get("descricao") or parsed.get("regra") or parsed.get("texto")
                    if valor:
                        return str(valor).strip()
            except (json.JSONDecodeError, TypeError):
                pass
        return texto

    return str(regra).strip()



class AgenteRefinamento:
    def aplicar_regras_locais(self, texto: str, regras: list[Any]) -> str:
        """Aplica regras de negócio de forma determinística quando a IA não está disponível."""
        texto_final = (texto or "").strip()
        if not texto_final or not regras:
            return texto_final

        for regra in regras:
            texto_regra = _extrair_texto_regra(regra)
            if not texto_regra:
                continue

            regra_lower = texto_regra.lower()
            # Só regras com trechos entre aspas são aplicáveis sem IA: sem aspas
            # não há como saber qual texto remover/incluir (antes, o texto da
            # própria regra acabava colado no relatório).
            frases = [f.strip() for f in re.findall(r"['\"]([^'\"]+)['\"]", texto_regra) if f.strip()]
            eh_substituicao = any(token in regra_lower for token in ["substitua", "troque", "substituir", "trocar"])
            if eh_substituicao and len(frases) < 2:
                # Sem aspas: "Substitua CECOTI MATRIZ por Matriz" (formato aceito no Codespaces).
                substituicao = re.match(
                    r"\s*(?:substitua|troque|substituir|trocar)\s+(.+?)\s+por\s+(.+?)\s*[.!?;]?\s*$",
                    texto_regra,
                    flags=re.IGNORECASE,
                )
                if substituicao:
                    origem = substituicao.group(1).strip().strip("'\"").strip()
                    destino = substituicao.group(2).strip().rstrip(".!?;").strip().strip("'\"").strip()
                    if origem and destino:
                        texto_final = re.sub(re.escape(origem), lambda _: destino, texto_final, flags=re.IGNORECASE)
                continue
            if not frases:
                continue

            if any(token in regra_lower for token in ["substitua", "troque", "substituir", "trocar"]):
                # "Substitua 'A' por 'B'": troca A por B. Com um só trecho não há
                # substituto conhecido, então o texto é mantido como está.
                if len(frases) >= 2:
                    antigo, novo = frases[0], frases[1]
                    texto_final = re.sub(re.escape(antigo), lambda _m: novo, texto_final, flags=re.IGNORECASE)
                continue

            if any(token in regra_lower for token in ["remova", "remover", "retire", "elimine", "exclua", "tirar"]):
                for frase in frases:
                    texto_final = re.sub(re.escape(frase), "", texto_final, flags=re.IGNORECASE)
                    texto_final = re.sub(r"\s{2,}", " ", texto_final)
                    texto_final = re.sub(r"\s+([.,;:])", r"\1", texto_final)
                    texto_final = re.sub(r"\s+([\)])", r"\1", texto_final)
                    texto_final = re.sub(r"([\(])\s+", r"\1", texto_final)
                    texto_final = texto_final.strip()
                continue

            if any(token in regra_lower for token in ["inclua", "adicione", "incluir", "adicionar", "insira", "garanta", "deve conter", "deve ter"]):
                for frase in frases:
                    if frase.lower() not in texto_final.lower():
                        texto_final = f"{texto_final.rstrip()} — {frase}"

        texto_final = re.sub(r"[ \t]+([.,;:])", r"\1", texto_final)
        texto_final = re.sub(r"[ \t]{2,}", " ", texto_final)
        return texto_final.strip()

    _aplicar_regras_local = aplicar_regras_locais  # nome antigo, usado em testes

    def refinar_relatorio(self, relatorio_bruto: str, regras: list[Any], *_, **__) -> str:
        """Aplica as regras cadastradas ao relatório (sem IA)."""
        if not relatorio_bruto or relatorio_bruto.strip() in ("", "Nenhum evento detectado."):
            return relatorio_bruto
        return self.aplicar_regras_locais(relatorio_bruto, regras)

    @staticmethod
    def gerar_resumo_auditoria(estatisticas: dict[str, Any], *_, **__) -> str | None:
        """Parágrafo curto com os números da auditoria (modelo de frase, sem IA)."""
        planejado = int(estatisticas.get("total_planejado") or 0)
        if not planejado:
            return None
        executado = int(estatisticas.get("total_executado") or 0)
        nao = int(estatisticas.get("total_nao_executado") or 0)
        sem_geo = int(estatisticas.get("total_sem_geolocalizacao") or 0)
        pct = float(estatisticas.get("percentual_execucao") or (100.0 * executado / planejado))
        frases = [f"{executado} de {planejado} pontos planejados foram confirmados pelo GPS ({pct:.0f}%)."]
        if nao:
            frases.append(f"{nao} ponto(s) não tiveram passagem registrada e merecem conferência.")
        if sem_geo:
            frases.append(f"{sem_geo} ponto(s) estão sem localização cadastrada e não puderam ser conferidos.")
        if pct >= 95:
            frases.append("Roteiro cumprido praticamente por completo.")
        elif pct < 70:
            frases.append("Execução abaixo do esperado: vale revisar o roteiro com o motorista.")
        return " ".join(frases)


agente_ia = AgenteRefinamento()
