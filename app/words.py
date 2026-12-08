"""
C3f: words compared without their small differences (no app imports: any module may use it).
"""
import unicodedata


def bare(text: str) -> str:
    """Small letters without accents: "Décembre" -> "decembre"."""
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(character for character in text if not unicodedata.combining(character))
