"""Rules load_pinecone.py and validate_pinecone.py must apply in the same way."""

from __future__ import annotations

import hashlib

MAX_ID_CHARS = 512


def valid_id(id_: str) -> bool:
    return bool(id_) and id_.isascii() and "\0" not in id_ and len(id_) <= MAX_ID_CHARS


def pinecone_id(id_: str) -> str:
    """Return the ID, or a hash of it if Pinecone would refuse it."""
    if valid_id(id_):
        return id_
    return "chroma-sha256-" + hashlib.sha256(id_.encode("utf-8", "surrogatepass")).hexdigest()


def is_zero(vector) -> bool:
    return not any(vector)
