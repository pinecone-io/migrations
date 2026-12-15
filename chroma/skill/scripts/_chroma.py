"""Shared Chroma helpers. CHROMA_CLIENT picks persistent, http, or cloud."""

from __future__ import annotations

import os

import chromadb


def get_client():
    kind = os.environ.get("CHROMA_CLIENT", "persistent")
    if kind == "persistent":
        return chromadb.PersistentClient(path=os.environ.get("CHROMA_PATH", "./chroma"))
    if kind == "http":
        return chromadb.HttpClient(
            host=os.environ.get("CHROMA_HOST", "localhost"),
            port=int(os.environ.get("CHROMA_PORT", "8000")),
        )
    if kind == "cloud":
        return chromadb.CloudClient(
            tenant=os.environ["CHROMA_TENANT"],
            database=os.environ["CHROMA_DATABASE"],
            api_key=os.environ["CHROMA_API_KEY"],
        )
    raise SystemExit(f"Unknown CHROMA_CLIENT: {kind!r}. Use persistent, http, or cloud.")


def collection_names(client) -> list[str]:
    # chromadb 0.6 returns names; earlier and later versions return Collection objects.
    return [c if isinstance(c, str) else c.name for c in client.list_collections()]


def open_collection(client, name: str):
    # Without None, Chroma rebuilds the stored function, which needs its package and API key.
    return client.get_collection(name, embedding_function=None)


def stored_configuration(collection) -> dict:
    # Not collection.configuration, which also rebuilds the embedding function.
    config = getattr(collection, "configuration_json", None)
    return config if isinstance(config, dict) else {}


def get_embedding_function(collection) -> dict | None:
    """Return the embedding function name and model Chroma stored, or None if unknown."""
    function = stored_configuration(collection).get("embedding_function") or {}
    if not function.get("name"):
        return None
    settings = function.get("config") or {}
    return {"name": function["name"], "model": settings.get("model_name") or settings.get("model")}


def get_metric(collection) -> tuple[str, str]:
    """Return (metric, source). Source is configuration, metadata, or default."""
    config = stored_configuration(collection)
    for index_type in ("hnsw", "spann"):
        section = config.get(index_type)
        if section and section.get("space"):
            return section["space"], "configuration"
    space = (collection.metadata or {}).get("hnsw:space")
    if space:
        return space, "metadata"
    return "l2", "default"
