# POD Business AI

An owner-controlled AI operating system for a print-on-demand business.

## Current milestone
This repository starts with a working local dashboard/API foundation. It includes a business command center, product/order/finance summary endpoints, an approval queue, a chat endpoint, and SQLite persistence for local development.

**It is not yet a fully autonomous live business.** Marketplace, supplier, payment, analytics and model integrations must be configured and tested before real operations.

## Run locally (Windows PowerShell)
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn backend.main:app --reload
```
Open http://127.0.0.1:8000. API docs: http://127.0.0.1:8000/docs

## AI configuration
The app works in safe demo/advisor mode without an API key. To connect a local OpenAI-compatible model server (for example, Ollama), set `AI_BASE_URL`, `AI_MODEL`, and optionally `AI_API_KEY` in `.env`. No paid provider is required by default.

## Safety
- Live publishing, price changes, discounts, refunds, ad spend, payments and deletion of live listings are approval-gated.
- Never put secrets in Git. Use environment variables.
- Do not treat demo data or AI-generated research as verified marketplace facts.
- Connect only official APIs and respect each platform's terms.
- Keep customer and order data private.

## Planned modules
Research, design assets, product lifecycle and 7-day evaluation, SEO/listing drafts, cost/profit calculator, marketing planner, orders/fulfilment, customer support drafts, finance, audit log, scheduled health checks, and integrations.
