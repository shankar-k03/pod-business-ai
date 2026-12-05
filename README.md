# POD Business AI

An owner-controlled AI operating system for a print-on-demand business.

## Current build — milestone 2 foundation
- Light dashboard with business overview and specialist department registry.
- Product idea capture and product pipeline status tracking.
- Product metrics can be entered individually; unavailable metrics stay unavailable rather than being assumed to be zero.
- Unit profit and margin estimator with configurable fee assumptions.
- Owner approval queue and audit log.
- Supabase PostgreSQL persistence when DATABASE_URL is configured; SQLite remains the local fallback.
- Optional OpenAI-compatible chat endpoint. Without a configured model, safe advisor mode reports only stored business facts.

This is still a development MVP, not a live autonomous store. The central manager now routes tasks to specialist roles, stores generated drafts and supplies recorded business context. A configured model is required for full natural-language specialist outputs. Marketplace, supplier, analytics, payments and scheduled monitoring integrations are not connected.

## Run locally (Windows PowerShell)
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn backend.main:app --reload
```
Open http://127.0.0.1:8000. API documentation: http://127.0.0.1:8000/docs

## Run tests
```powershell
pytest -q
```

## Optional AI model
Set `AI_BASE_URL`, `AI_MODEL`, and optionally `AI_API_KEY` in `.env` for an OpenAI-compatible chat-completions endpoint. No provider is enabled by default. Do not commit API keys.

## Product lifecycle
The API supports controlled internal transitions through research, design, draft, approval and evaluation states. Publishing is deliberately blocked until a verified marketplace integration and owner approval exist. Archiving is not automatic; an archive request enters the approval queue.

## Safety and deployment
- Never put secrets in Git.
- Live publishing, price changes, discounts, refunds, ad spend, payments and destructive actions require owner approval and verified integrations.
- Approval decisions are recorded; the current demo does not execute external actions.
- Use official APIs and follow marketplace/supplier terms.
- The current app has no user authentication. Do not expose it publicly or store sensitive customer data until authentication, authorization, HTTPS, secure database configuration and backups are implemented.
- SQLite is for local development / a single persistent host. A cloud multi-user deployment needs a managed database adapter and migrations.


## Supabase database setup
1. Create a Supabase project and open Project Settings → Database → Connection string.
2. Copy the Session pooler URI (or direct URI if your network supports IPv6). Set it as DATABASE_URL; keep the password private.
3. Add sslmode=require to the URI if it does not already include SSL mode.
4. Put it in your local .env or deployment platform's secret/environment settings. Never commit .env.
5. Restart the API. The backend creates the required tables in Supabase Postgres on startup. If DATABASE_URL is empty, it uses local SQLite.

The backend connects directly to Supabase Postgres using psycopg; the browser never receives database credentials. Configure backups and restrict database access before production use.
