"""Conservative text normalization for game identity matching."""

import re
import unicodedata


class NormalizationService:
    """Normalize only formatting and punctuation; retain subtitles/editions."""

    _whitespace = re.compile(r"\s+")
    _punctuation = re.compile(r"[^\w\s]", flags=re.UNICODE)

    @classmethod
    def normalize_title(cls, title: str) -> str:
        if not title or not title.strip():
            raise ValueError("game title cannot be empty")
        normalized = unicodedata.normalize("NFKC", title).casefold().strip()
        normalized = normalized.replace("&", " and ")
        normalized = cls._punctuation.sub(" ", normalized)
        normalized = cls._whitespace.sub(" ", normalized).strip()
        if not normalized:
            raise ValueError("normalized game title cannot be empty")
        return normalized

    @classmethod
    def normalize_store_name(cls, name: str) -> str:
        return cls.normalize_title(name)
