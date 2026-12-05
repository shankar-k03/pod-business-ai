"""Resilient OpenRouter client with ordered free-model fallback."""
from __future__ import annotations
import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any
import httpx

logger = logging.getLogger(__name__)
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_PRIMARY = "nvidia/nemotron-3-ultra-550b-a55b:free"
DEFAULT_FAST = "baidu/ernie-5.5-flash-preview:free"
DEFAULT_BACKUP = "nvidia/nemotron-3.5-lightning:free"
_FAILURES: dict[str, int] = {}
_OPEN_UNTIL: dict[str, float] = {}
_COOLDOWN_SECONDS = 45
_FAILURE_THRESHOLD = 2

@dataclass(frozen=True)
class ModelReply:
    content: str
    model: str

def model_order(task_class: str = "complex") -> list[str]:
    primary = os.getenv("AI_MODEL_PRIMARY", DEFAULT_PRIMARY).strip()
    fast = os.getenv("AI_MODEL_FAST", DEFAULT_FAST).strip()
    backup = os.getenv("AI_MODEL_BACKUP", DEFAULT_BACKUP).strip()
    candidates = [fast, primary, backup] if task_class == "routine" else [primary, fast, backup]
    return list(dict.fromkeys(model for model in candidates if model))

def model_health() -> dict[str, Any]:
    now = time.monotonic()
    models = dict.fromkeys([os.getenv("AI_MODEL_PRIMARY", DEFAULT_PRIMARY),
                            os.getenv("AI_MODEL_FAST", DEFAULT_FAST),
                            os.getenv("AI_MODEL_BACKUP", DEFAULT_BACKUP)])
    return {"provider": "openrouter",
            "configured": bool((os.getenv("OPENROUTER_API_KEY") or os.getenv("AI_API_KEY") or "").strip()),
            "models": {m: {"failures": _FAILURES.get(m, 0),
                           "circuit": "open" if _OPEN_UNTIL.get(m, 0) > now else "closed"} for m in models}}

def _mark_success(model: str) -> None:
    _FAILURES[model] = 0
    _OPEN_UNTIL.pop(model, None)

def _mark_failure(model: str) -> None:
    _FAILURES[model] = _FAILURES.get(model, 0) + 1
    if _FAILURES[model] >= _FAILURE_THRESHOLD:
        _OPEN_UNTIL[model] = time.monotonic() + _COOLDOWN_SECONDS

async def generate(messages: list[dict[str, str]], task_class: str = "complex") -> ModelReply | None:
    api_key = (os.getenv("OPENROUTER_API_KEY") or os.getenv("AI_API_KEY") or "").strip()
    if not api_key:
        return None
    base = (os.getenv("AI_BASE_URL") or OPENROUTER_BASE_URL).strip().rstrip("/")
    timeout = max(5.0, min(float(os.getenv("AI_TIMEOUT_SECONDS", "30")), 90.0))
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
               "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "http://localhost"),
               "X-Title": os.getenv("OPENROUTER_APP_NAME", "POD Business AI")}
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=8.0)) as client:
        for model in model_order(task_class):
            if _OPEN_UNTIL.get(model, 0) > time.monotonic():
                continue
            for attempt in range(2):
                try:
                    response = await client.post(base + "/chat/completions", headers=headers,
                        json={"model": model, "messages": messages, "temperature": 0.3})
                    if response.status_code in (401, 403):
                        logger.error("OpenRouter authentication/permission failure; verify server-side API key.")
                        return None
                    if (response.status_code == 429 or response.status_code >= 500) and attempt == 0:
                        await asyncio.sleep(0.5)
                        continue
                    response.raise_for_status()
                    content = response.json()["choices"][0]["message"]["content"]
                    if not isinstance(content, str) or not content.strip():
                        raise ValueError("Empty model response")
                    _mark_success(model)
                    return ModelReply(content=content.strip(), model=model)
                except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError, ValueError, KeyError) as exc:
                    logger.warning("Model request failed for %s (%s)", model, type(exc).__name__)
                    if attempt == 1:
                        _mark_failure(model)
    return None
