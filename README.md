# POD Business AI

An owner-controlled AI workspace for planning and operating a print-on-demand business.

## Current capabilities
- Light dashboard with product pipeline, order totals, revenue and estimated profit.
- Product creation, editing, metrics, lifecycle controls and safe deletion rules.
- Order creation, updates and duplicate external-ID protection.
- Profit and fee estimator.
- Approval queue and audit history. Decisions are recorded; external actions are not silently executed.
- Central manager routes tasks to ten specialist roles with role-specific objectives, workflows, deliverables and safety boundaries; drafts are generated through the configured shared model router.
- Persistent AI chat history stored in the existing audit log and restored in the dashboard.
- Business performance reports: recorded revenue, estimated profit, average order value, margin, order statuses, top products and verified metric coverage.
- NVIDIA hosted model routing with primary, fast and backup model selection.
- Supabase REST persistence for hosted data, with SQLite for local development and automated tests.

This is a development MVP, not a live autonomous store. Marketplace publishing, supplier ordering, payments, refunds, customer messaging and scheduled monitoring are not connected.

## Run locally (Windows PowerShell)
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn backend.main:app --reload
```

Open http://127.0.0.1:8000. API documentation: http://127.0.0.1:8000/docs

## Supabase setup

The backend uses the Supabase Data API (PostgREST); it does not need a database connection string or DATABASE_URL.

1. In Supabase, open Project Settings → API Keys.
2. Copy the Project URL into SUPABASE_URL.
3. Copy a server-side Secret key (sb_secret_...) into SUPABASE_SECRET_KEY.
4. Put both values in the backend environment or local .env file. Never put the secret key in frontend code, Git, chat, or a public document.
5. Ensure the Data API is enabled and the tables below are available to the Data API schema.
6. Restart the backend. The startup check verifies access to all five tables.

Required tables: products, orders, approvals, audit_log and agent_runs. The SQL schema for these tables is managed in the Supabase SQL Editor; the application does not attempt to run DDL through the REST API.

When both Supabase variables are present, the API uses Supabase. If they are absent, it uses local SQLite at DATABASE_PATH. No DATABASE_URL is used.

## Optional AI model

Set NVIDIA_API_KEY in the backend environment. The model router uses NVIDIA's OpenAI-compatible endpoint and configured primary, fast and backup model names. Never commit API keys.

## Tests
```powershell
pytest -q
```

## Product lifecycle and safety
Publishing is deliberately blocked until a verified marketplace integration and explicit owner approval exist. Archiving requires an approval request. The approval queue records decisions but does not execute external actions.

## Owner authentication and permissions

- Hosted Supabase mode refuses to start unless OWNER_PASSWORD and SESSION_SECRET are configured.
- Owner login uses a signed, expiring HttpOnly, SameSite=Strict cookie; the browser never receives the Supabase secret key.
- OWNER_ROLE supports owner (full control), operator (business operations but no destructive/admin approvals) and viewer (read-only).
- Mutating requests with a supplied Origin are checked against the app origin. Configure CORS_ORIGINS to the exact frontend origin when hosting separately.
- Set APP_ENV=production (or COOKIE_SECURE=true) behind HTTPS so the session cookie is Secure.
- Use a long, unique owner password and a randomly generated SESSION_SECRET; keep both only in backend environment variables. Rotate them if exposed.
- Local SQLite development without OWNER_PASSWORD remains accessible for convenience. This bypass must not be used for a public deployment.
- This is single-owner credential authentication with configurable access role, not multi-user account provisioning. Add individual accounts before sharing access with multiple staff.

A Supabase secret key bypasses Row Level Security. Never expose it in browser code or a public repository. Keep backups enabled before production use.
