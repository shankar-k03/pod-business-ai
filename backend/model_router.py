"""Resilient NVIDIA hosted inference client with ordered model fallback."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_PRIMARY = "nvidia/nemotron-3-ultra-550b-a55b"
DEFAULT_FAST = "nvidia/nemotron-3.5-bolt-e4b"
DEFAULT_BACKUP = "nvidia/nemotron-3.5-lightning-30b-a3b"

_FAILURES: dict[str, int] = {}
_OPEN_UNTIL: dict[str, float] = {}
_COOLDOWN_SECONDS = 45
_FAILURE_THRESHOLD = 2


@dataclass(frozen=True)
class ModelReply:
    content: str
    model: str


def _configured_model(secret_name: str, legacy_name: str, default: str) -> str:
    return (os.getenv(secret_name) or os.getenv(legacy_name) or default).strip()


def model_order(task_class: str = "complex") -> list[str]:
    primary = _configured_model("PRIMARY_MODEL", "AI_MODEL_PRIMARY", DEFAULT_PRIMARY)
    fast = _configured_model("FAST_MODEL", "AI_MODEL_FAST", DEFAULT_FAST)
    backup = _configured_model("BACKUP_MODEL", "AI_MODEL_BACKUP", DEFAULT_BACKUP)
    candidates = [fast, primary, backup] if task_class == "routine" else [primary, fast, backup]
    return list(dict.fromkeys(model for model in candidates if model))


def model_health() -> dict[str, Any]:
    now = time.monotonic()
    models = model_order("complex")
    return {
        "provider": "nvidia",
        "configured": bool(os.getenv("NVIDIA_API_KEY", "").strip()),
        "models": {
            model: {
                "failures": _FAILURES.get(model, 0),
                "circuit": "open" if _OPEN_UNTIL.get(model, 0) > now else "closed",
            }
            for model in models
        },
    }


def _mark_success(model: str) -> None:
    _FAILURES[model] = 0
    _OPEN_UNTIL.pop(model, None)


def _mark_failure(model: str) -> None:
    _FAILURES[model] = _FAILURES.get(model, 0) + 1
    if _FAILURES[model] >= _FAILURE_THRESHOLD:
        _OPEN_UNTIL[model] = time.monotonic() + _COOLDOWN_SECONDS


async def generate(
    messages: list[dict[str, str]], task_class: str = "complex"
) -> ModelReply | None:
    api_key = os.getenv("NVIDIA_API_KEY", "").strip()
    if not api_key:
        return None

    base = os.getenv("NVIDIA_BASE_URL", NVIDIA_BASE_URL).strip().rstrip("/")
    timeout = max(5.0, min(float(os.getenv("AI_TIMEOUT_SECONDS", "45")), 90.0))
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=8.0)) as client:
        for model in model_order(task_class):
            if _OPEN_UNTIL.get(model, 0) > time.monotonic():
                continue

            for attempt in range(2):
                try:
                    response = await client.post(
                        base + "/chat/completions",
                        headers=headers,
                        json={
                            "model": model,
                            "messages": messages,
                            "temperature": 0.3,
                            "max_tokens": int(os.getenv("AI_MAX_TOKENS", "2048")),
                        },
                    )

                    if response.status_code in (401, 403):
                        logger.error("NVIDIA authentication/permission failure; check NVIDIA_API_KEY and model access.")
                        return None

                    if response.status_code == 429 or response.status_code >= 500:
                        if attempt == 0:
                            await asyncio.sleep(0.7)
                            continue

                    response.raise_for_status()
                    payload = response.json()
                    content = payload["choices"][0]["message"]["content"]
                    if not isinstance(content, str) or not content.strip():
                        raise ValueError("Empty model response")

                    _mark_success(model)
                    return ModelReply(content=content.strip(), model=model)

                except (
                    httpx.TimeoutException,
                    httpx.TransportError,
                    httpx.HTTPStatusError,
                    ValueError,
                    KeyError,
                    IndexError,
                ) as exc:
                    logger.warning("NVIDIA model request failed for %s (%s)", model, type(exc).__name__)
                    if attempt == 1:
                        _mark_failure(model)

    return None
