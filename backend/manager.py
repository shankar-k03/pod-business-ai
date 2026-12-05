"""Central task router for POD Business AI.

Specialist roles share one configured model endpoint. This module does not create
separate autonomous services and never executes external business actions.
"""
from __future__ import annotations

from typing import Any

from backend.agents import AGENTS

ROLE_KEYWORDS = {
    "research": ("research", "niche", "trend", "competitor", "audience", "market"),
    "design": ("design", "artwork", "graphic", "illustration", "mockup", "visual"),
    "product": ("product", "variant", "catalog", "lifecycle", "listing"),
    "seo": ("seo", "keyword", "title", "description", "tags", "search ranking"),
    "finance": ("profit", "margin", "cost", "price", "pricing", "fee", "revenue", "budget"),
    "marketing": ("marketing", "campaign", "promotion", "social", "advert", "growth"),
    "sales": ("sales", "order", "conversion", "selling"),
    "support": ("customer", "support", "complaint", "refund", "review", "feedback"),
    "operations": ("fulfil", "shipping", "supplier", "delivery", "inventory", "operations"),
}


def route_task(task: str, requested_department: str | None = None) -> str:
    valid = {agent["id"] for agent in AGENTS}
    if requested_department:
        selected = requested_department.strip().lower()
        if selected not in valid:
            raise ValueError(f"Unknown department. Choose one of: {', '.join(sorted(valid))}")
        return selected
    lowered = task.lower()
    scores = {
        role: sum(1 for keyword in keywords if keyword in lowered)
        for role, keywords in ROLE_KEYWORDS.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] else "ceo"


def build_agent_context(snapshot: dict[str, Any]) -> str:
    return (
        "Verified records currently stored in this application (not external market data):\n"
        f"{snapshot}\n"
        "If a value is absent, say it is unknown. Do not invent sales, traffic, competitors, trends, "
        "supplier quotes, platform fees, customer feedback or completed actions."
    )
