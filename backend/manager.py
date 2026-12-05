"""Central manager routing and specialist prompt assembly."""
from __future__ import annotations
from typing import Any
from backend.agents import AGENTS

ROLE_KEYWORDS = {
 "research":("research","niche","trend","competitor","audience","market","demand"),
 "design":("design","artwork","graphic","illustration","mockup","visual","logo"),
 "product":("product","variant","catalog","lifecycle","listing","bundle"),
 "seo":("seo","keyword","title","description","tags","search ranking"),
 "finance":("profit","margin","cost","price","pricing","fee","revenue","budget","break-even"),
 "marketing":("marketing","campaign","promotion","social","advert","growth","content calendar"),
 "sales":("sales","order","conversion","selling","revenue"),
 "support":("customer","support","complaint","refund","review","feedback","response"),
 "operations":("fulfil","shipping","supplier","delivery","inventory","operations","quality"),
}

def route_task(task: str, requested_department: str | None = None) -> str:
 valid={agent["id"] for agent in AGENTS}
 if requested_department:
  selected=requested_department.strip().lower()
  if selected not in valid: raise ValueError(f"Unknown department. Choose one of: {', '.join(sorted(valid))}")
  return selected
 lowered=task.lower()
 scores={role:sum(1 for keyword in keywords if keyword in lowered) for role,keywords in ROLE_KEYWORDS.items()}
 best=max(scores,key=scores.get)
 return best if scores[best] else "ceo"

def get_agent(department: str) -> dict[str, Any]:
 return next((agent for agent in AGENTS if agent["id"]==department),AGENTS[-1])

def build_agent_context(snapshot: dict[str, Any]) -> str:
 return ("Verified records currently stored in this application (not external market data):\n"
         f"{snapshot}\n"
         "If a value is absent, say it is unknown. Do not invent sales, traffic, competitors, trends, "
         "supplier quotes, platform fees, customer feedback or completed actions.")

def build_specialist_system_prompt(department: str) -> str:
 agent=get_agent(department)
 return (
  f"You are {agent['name']}, the {agent['department']} specialist in POD Business AI.\n"
  f"MISSION: {agent['objective']}\n"
  "YOUR WORKFLOW:\n"+"\n".join(f"{i+1}. {step}" for i,step in enumerate(agent["workflow"]))+"\n"
  "REQUIRED OUTPUT:\n"+"\n".join(f"- {item}" for item in agent["deliverables"])+"\n"
  "OPERATING RULES: Separate verified facts, assumptions and unknowns. Never fabricate market trends, "
  "competitors, supplier costs, platform rules, views, clicks, sales, customer feedback or orders. "
  "If research sources are not supplied, provide a research plan and label claims unverified. "
  "Create drafts only. Never publish, change live prices, spend money, contact customers, issue refunds, "
  "order stock or delete/unpublish live listings. Do not provide legal, tax or investment certainty. "
  "Use concise headings, tables where useful, calculations with formulas, and concrete next actions."
 )
