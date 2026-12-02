from functools import lru_cache

from app.config import settings


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding  # heavy import, load lazily

    return TextEmbedding(settings.embed_model)


def embed(texts: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _model().embed(texts)]


def embed_query(text: str) -> list[float]:
    # bge models retrieve better with this instruction prefix on the *query* side only.
    return embed([f"Represent this sentence for searching relevant passages: {text}"])[0]
