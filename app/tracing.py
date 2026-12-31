"""Langfuse tracing. Without keys, every call here does nothing."""

from functools import lru_cache

from langfuse import Langfuse

from app.config import get_settings


@lru_cache
def get_tracer() -> Langfuse:
    s = get_settings()
    secret = s.langfuse_secret_key.get_secret_value()
    enabled = bool(s.langfuse_public_key and secret)
    return Langfuse(
        public_key=s.langfuse_public_key or "off",
        secret_key=secret or "off",
        base_url=s.langfuse_base_url,
        tracing_enabled=enabled,
    )


def tracing_enabled() -> bool:
    s = get_settings()
    return bool(s.langfuse_public_key and s.langfuse_secret_key.get_secret_value())
