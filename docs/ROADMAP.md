# Product roadmap

## Milestone 1 — foundation
- [x] FastAPI application and local SQLite development database
- [x] Light dashboard, product idea entry, basic business summary
- [x] Chat endpoint with optional OpenAI-compatible local model
- [x] Audit log and approval queue foundation
- [ ] Automated tests and validation

## Milestone 2 — real POD business data
- [ ] Supabase PostgreSQL adapter and migrations
- [ ] Products, variants, suppliers, cost components and currencies
- [ ] Orders, refunds, fulfilment and returns with source timestamps
- [ ] Import/export CSV and reconciliation

## Milestone 3 — specialist AI roles
- [ ] Central orchestrator and role registry
- [ ] Research, design brief, SEO, pricing, marketing, finance, support and operations roles
- [ ] Tool permissions, evidence links, confidence and unknown-data handling
- [ ] Conversation memory scoped to this business

## Milestone 4 — product lifecycle
- [ ] IDEA → RESEARCHED → DESIGNED → DRAFT → PENDING_APPROVAL → APPROVED → PUBLISHED → EVALUATING → WINNER / RETEST / ARCHIVED
- [ ] 7-day evaluation with unavailable metrics kept NULL, not zero
- [ ] Never archive products with open orders, refunds or customer obligations
- [ ] Owner approval for live unpublishing/deletion

## Milestone 5 — integrations and monitoring
- [ ] Official marketplace and POD supplier integrations after eligibility/policy checks
- [ ] Scheduled health checks and alerting
- [ ] SEO, niche and competitor research with source/date attribution
- [ ] Marketing campaign drafts and performance experiments

## Non-negotiable controls
No autonomous spending, ads, payments, refunds, live price changes, publishing, or destructive actions. Require explicit owner approval and write an audit record. Never fabricate sales, views, clicks, supplier terms, trends or competitor metrics.
