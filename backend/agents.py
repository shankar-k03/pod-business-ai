"""Role definitions for the POD Business AI manager.

These are capability boundaries and routing metadata, not separate running models.
The central manager can delegate to these roles when an AI provider is configured.
"""

AGENTS = [
    {"id": "research", "name": "Research Analyst", "department": "Research",
     "responsibilities": ["niche research", "trend and competitor evidence", "audience analysis"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "design", "name": "Design Director", "department": "Creative",
     "responsibilities": ["original design briefs", "visual direction", "mockup planning"],
     "requires_evidence": False, "status": "role_ready"},
    {"id": "product", "name": "Product Manager", "department": "Products",
     "responsibilities": ["product catalog", "variants", "lifecycle tracking", "7-day evaluation"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "seo", "name": "SEO & Listing Specialist", "department": "Listings",
     "responsibilities": ["titles", "descriptions", "tags", "keyword drafts"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "finance", "name": "Finance Controller", "department": "Finance",
     "responsibilities": ["unit economics", "fees", "profit and margin estimates", "currency-aware reporting"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "marketing", "name": "Growth Manager", "department": "Marketing",
     "responsibilities": ["campaign plans", "content drafts", "experiment tracking"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "sales", "name": "Sales Analyst", "department": "Sales",
     "responsibilities": ["order analysis", "product performance", "sales summaries"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "support", "name": "Customer Relations Manager", "department": "Customer Care",
     "responsibilities": ["support response drafts", "feedback classification", "issue summaries"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "operations", "name": "Operations Manager", "department": "Operations",
     "responsibilities": ["fulfilment tracking", "supplier coordination", "exception monitoring"],
     "requires_evidence": True, "status": "role_ready"},
    {"id": "ceo", "name": "CEO / Central Business Manager", "department": "Management",
     "responsibilities": ["cross-department summaries", "prioritisation", "owner decision briefs"],
     "requires_evidence": True, "status": "orchestrator_role"},
]
