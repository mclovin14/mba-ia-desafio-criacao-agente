"""Parser e tools de consulta sob demanda ao regulamento interno (`dados/regulamento.md`).

GARANTIA 4: o regulamento nunca é carregado nas instruções de nenhum agente;
apenas o índice de títulos, um capítulo específico ou até 3 artigos relevantes
são retornados sob demanda.
"""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Any
import unicodedata

from aurora.config import DATA_DIR

_CAPITULO_RE = re.compile(r"^## (Capítulo ([IVXLCDM]+): (.+))$", re.MULTILINE)
_ARTIGO_RE = re.compile(r"(?=^\*\*Art\.\s+\d+)", re.MULTILINE)

_ARABICO_PARA_ROMANO: dict[str, str] = {
    "1": "I",
    "2": "II",
    "3": "III",
    "4": "IV",
    "5": "V",
    "6": "VI",
    "7": "VII",
    "8": "VIII",
    "9": "IX",
    "10": "X",
    "11": "XI",
    "12": "XII",
    "13": "XIII",
    "14": "XIV",
}

_STOPWORDS_PT: set[str] = {
    "a", "o", "as", "os", "e", "em", "de", "da", "do", "das", "dos",
    "no", "na", "nos", "nas", "ao", "aos", "um", "uma", "uns", "umas",
    "para", "por", "com", "sem", "que", "qual", "quais", "como", "ate",
    "se", "ou", "me", "meu", "minha", "pode", "posso", "ser", "esta",
    "este", "essa", "esse", "sao", "sobre", "quando", "onde", "tem",
    "funciona", "horario", "horarios",
}


def _normalizar(texto: str) -> str:
    sem_acentos = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", sem_acentos.lower()).strip()


@lru_cache(maxsize=1)
def _carregar_capitulos() -> list[dict[str, Any]]:
    caminho = DATA_DIR / "regulamento.md"
    texto = caminho.read_text(encoding="utf-8")
    matches = list(_CAPITULO_RE.finditer(texto))
    capitulos: list[dict[str, Any]] = []

    for idx, match in enumerate(matches):
        inicio = match.start()
        fim = matches[idx + 1].start() if idx + 1 < len(matches) else len(texto)
        conteudo = texto[inicio:fim].strip()
        cabecalho = match.group(1).strip()
        numero = match.group(2).strip()
        titulo = match.group(3).strip()

        corpo = conteudo.split("\n", 1)[1].strip() if "\n" in conteudo else ""
        artigos = [
            trecho.strip()
            for trecho in _ARTIGO_RE.split(corpo)
            if trecho.strip().startswith("**Art.")
        ]

        capitulos.append(
            {
                "numero": numero,
                "cabecalho": cabecalho,
                "titulo": titulo,
                "conteudo": conteudo,
                "artigos": artigos,
            }
        )

    return capitulos


def listar_capitulos_regulamento() -> dict[str, Any]:
    """Lista apenas os números e títulos dos capítulos do regulamento interno."""
    capitulos = [
        {"numero": cap["numero"], "titulo": cap["titulo"]}
        for cap in _carregar_capitulos()
    ]
    return {"capitulos": capitulos}


def ler_capitulo_regulamento(capitulo: str) -> dict[str, Any]:
    """Lê exclusivamente o conteúdo de um único capítulo do regulamento interno.

    Aceita número romano ('IV'), número arábico ('4'), 'Capítulo IV' ou título ('Piscina').
    """
    alvo = _normalizar(capitulo or "")
    if not alvo:
        return {
            "ok": False,
            "erro": (
                "Informe um capítulo. Use listar_capitulos_regulamento para ver "
                "os capítulos disponíveis."
            ),
        }

    alvo_sem_prefixo = re.sub(r"^capitulo\s+", "", alvo).strip()
    alvo_romano = _ARABICO_PARA_ROMANO.get(alvo_sem_prefixo, alvo_sem_prefixo).upper()

    capitulos = _carregar_capitulos()
    for cap in capitulos:
        if cap["numero"] == alvo_romano:
            return {"ok": True, "capitulo": cap["cabecalho"], "conteudo": cap["conteudo"]}

    for cap in capitulos:
        titulo_norm = _normalizar(cap["titulo"])
        cabecalho_norm = _normalizar(cap["cabecalho"])
        if alvo == titulo_norm or alvo == cabecalho_norm or alvo in titulo_norm:
            return {"ok": True, "capitulo": cap["cabecalho"], "conteudo": cap["conteudo"]}

    return {
        "ok": False,
        "erro": (
            "Capítulo não encontrado. Use listar_capitulos_regulamento para ver "
            "os capítulos disponíveis."
        ),
    }


def buscar_artigos_regulamento(termos: str) -> dict[str, Any]:
    """Busca e retorna no máximo os 3 artigos mais relevantes para os termos informados."""
    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]+", _normalizar(termos or ""))
        if len(tok) >= 3 and tok not in _STOPWORDS_PT
    ]
    if not tokens:
        return {"ok": True, "resultados": []}

    pontuados: list[tuple[int, str, str]] = []
    for cap in _carregar_capitulos():
        titulo_norm = _normalizar(cap["titulo"])
        bonus_titulo = sum(3 for tok in tokens if tok in titulo_norm)
        for artigo in cap["artigos"]:
            artigo_norm = _normalizar(artigo)
            acertos = sum(1 for tok in tokens if tok in artigo_norm)
            if acertos > 0:
                score = acertos * 2 + bonus_titulo
                pontuados.append((score, cap["cabecalho"], artigo))

    pontuados.sort(key=lambda item: item[0], reverse=True)
    resultados = [
        {"capitulo": cabecalho, "artigo": artigo}
        for _score, cabecalho, artigo in pontuados[:3]
    ]
    return {"ok": True, "resultados": resultados}
