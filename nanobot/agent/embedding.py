"""Embedding and tokenizer builders for the memstore memory backend."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nanobot.config.schema import MemstoreConfig

from loguru import logger

EmbeddingFn = Callable[[str], list[float]]
TokenizerFn = Callable[[str], Iterable[str]]


def build_fts5_tokenizer_fn(config: "MemstoreConfig") -> TokenizerFn | None:
    """Return a tokenizer function for FTS5 indexing, or None to use FTS5 defaults.

    "jieba" uses jieba.cut_for_search, which significantly improves CJK search
    quality by segmenting Chinese text into meaningful tokens before indexing.
    "none" falls back to FTS5's built-in unicode61 tokenizer.
    """
    if config.tokenizer == "none":
        return None
    try:
        import jieba

        logger.info("Using jieba tokenizer for FTS5 indexing")
        return jieba.cut_for_search
    except ImportError:
        logger.warning("jieba not installed; falling back to FTS5 unicode61 tokenizer")
        return None


def build_embedding_fn(config: "MemstoreConfig") -> EmbeddingFn | None:
    """Build and probe the configured embedding function.

    Returns None if the embedding service is unreachable; the caller should
    raise an appropriate error in that case.
    """
    if config.embedding_provider == "openai_compatible":
        return _make_openai_compatible_embedding_fn(
            api_base=config.embedding_api_base,
            api_key=config.embedding_api_key,
            model=config.embedding_model,
        )
    return _make_ollama_embedding_fn(
        base_url=config.ollama_base_url,
        model=config.embedding_model,
    )


def _make_openai_compatible_embedding_fn(
    api_base: str, api_key: str, model: str
) -> EmbeddingFn | None:
    """Return an OpenAI-compatible EmbeddingFn, or None if the endpoint is unreachable.

    Works with OpenAI, SiliconFlow, and any other service that implements
    POST /embeddings with the standard request/response shape.
    """
    import httpx

    def _embed(text: str) -> list[float]:
        resp = httpx.post(
            f"{api_base.rstrip('/')}/embeddings",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "input": text},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["data"][0]["embedding"]

    try:
        _embed("probe")
        logger.info("Remote embedding ready (model={}, base={})", model, api_base)
        return _embed
    except Exception as exc:
        logger.error(
            "Remote embedding unavailable (model={}, base={}): {}", model, api_base, exc
        )
        return None


def _make_ollama_embedding_fn(base_url: str, model: str) -> EmbeddingFn | None:
    """Return an Ollama-backed EmbeddingFn, or None if Ollama is unreachable.

    Probes Ollama once at startup. If the probe fails (Ollama not running or
    model not pulled), logs an error and returns None — the caller will raise.
    """
    import httpx

    def _embed(text: str) -> list[float]:
        resp = httpx.post(
            f"{base_url}/api/embeddings",
            json={"model": model, "prompt": text},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["embedding"]

    try:
        _embed("probe")
        logger.info("Ollama embedding ready (model={})", model)
        return _embed
    except Exception as exc:
        logger.error("Ollama embedding unavailable (model={}): {}", model, exc)
        return None
