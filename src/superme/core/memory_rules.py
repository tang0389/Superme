"""P12 name rules for memory duplicates and graph entities. Each rule follows a published implementation; no thresholds
are invented here.

- Fuzzy names: Graphiti graphiti_core/utils/maintenance/dedup_helpers.py (main, read 2026-11-06): lowercase and collapse
  whitespace; the fuzzy form keeps [a-z0-9' ]; names shorter than 6 characters with fewer than 2 words, or with character
  Shannon entropy below 1.5, skip fuzzy matching; 3-gram shingles of the name without spaces; Jaccard >= 0.9 is the same
  name. Exact Jaccard is computed instead of Graphiti's MinHash/LSH, which only speeds up large collections.
- Generic names: every word is a spaCy English or GraphRAG stop word (stopwords.py), or LightRAG's rule that an all-digit
  name shorter than 3 characters is dropped.
"""

from __future__ import annotations

import math
import re
import unicodedata

from .stopwords import STOP_WORDS

FUZZY_JACCARD = 0.9  # Graphiti _FUZZY_JACCARD_THRESHOLD
_MIN_NAME_LENGTH, _MIN_TOKEN_COUNT, _ENTROPY = 6, 2, 1.5  # Graphiti _MIN_NAME_LENGTH, _MIN_TOKEN_COUNT, _NAME_ENTROPY_THRESHOLD
_WORD = re.compile(r"[\w'‘’]+")


def exact_form(name: str) -> str:
    return re.sub(r"\s+", " ", name.lower()).strip()


def fuzzy_form(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", exact_form(name)).strip())


def _entropy(form: str) -> float:
    counts: dict[str, int] = {}
    for char in form.replace(" ", ""):
        counts[char] = counts.get(char, 0) + 1
    total = sum(counts.values())
    return -sum(count / total * math.log2(count / total) for count in counts.values()) if total else 0.0


def fuzzy_eligible(form: str) -> bool:
    if len(form) < _MIN_NAME_LENGTH and len(form.split()) < _MIN_TOKEN_COUNT:
        return False
    return _entropy(form) >= _ENTROPY


def shingles(form: str) -> set[str]:
    cleaned = form.replace(" ", "")
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[index:index + 3] for index in range(len(cleaned) - 2)}


def jaccard(first: set[str], second: set[str]) -> float:
    if not first or not second:
        return 0.0
    union = len(first | second)
    return len(first & second) / union if union else 0.0


def ascii_name(name: str) -> bool:
    """Graphiti's fuzzy form keeps only [a-z0-9' ], so it is defined for ASCII names; a name with other letters (e.g.
    'SQLite 恢复数据库') would shrink to its ASCII part and look identical to unrelated names. Such names are matched
    exactly only (contract §7: no fuzzy matching for Chinese names)."""
    return all(char.isascii() or not char.isalnum() for char in name)


def fuzzy_shingles(name: str) -> set[str] | None:
    """The name's shingles, or None when it is not eligible for fuzzy matching (Graphiti gates only the incoming name)."""
    form = fuzzy_form(name)
    return shingles(form) if ascii_name(name) and fuzzy_eligible(form) else None


def shingle_index(candidates: dict[str, str]) -> dict[str, set[str]]:
    """id -> shingles of the candidate's name, computed once per batch (Graphiti builds its candidate index once per run)."""
    return {key: shingles(fuzzy_form(name)) for key, name in candidates.items() if ascii_name(name)}


def fuzzy_matches(name: str, index: dict[str, set[str]]) -> dict[str, float]:
    """Indexed candidates that are the same name as `name` under the fuzzy rule, with their Jaccard."""
    incoming = fuzzy_shingles(name)
    if incoming is None:
        return {}
    scores = {key: jaccard(incoming, other) for key, other in index.items()}
    return {key: score for key, score in scores.items() if score >= FUZZY_JACCARD}


def generic(name: str) -> bool:
    words = _WORD.findall(name.casefold())
    if not words or all(word in STOP_WORDS for word in words):
        return True
    stripped = unicodedata.normalize("NFKC", name).strip()  # LightRAG converts full-width digits, then matches ^[0-9]+$
    return re.fullmatch(r"[0-9]+", stripped) is not None and len(stripped) < 3
