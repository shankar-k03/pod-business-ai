# Product roadmap

## Milestone 1 — foundation
- [x] FastAPI application and local SQLite development database
- [x] Light dashboard, product idea entry, business summary
- [x] Chat endpoint with optional OpenAI-compatible model
- [x] Audit log and approval queue foundation
- [x] Initial API tests and GitHub Actions test workflow

## Milestone 2 — product and finance foundations
- [x] Product pipeline and controlled lifecycle transitions
- [x] Product metric availability flags; unavailable data is not treated as zero
- [x] Unit profit and margin estimator
- [x] Specialist department role registry
- [x] Approval request creation and decision audit
- [ ] PostgreSQL adapter and schema migrations
- [ ] Product variants, supplier catalog and cost components
- [ ] Orders, refunds, fulfilment and returns with source timestamps
- [ ] CSV import/export and reconciliation

## Milestone 3 — specialist AI orchestration
- [x] Initial specialist role registry
- [x] Central manager routing and delegation (single shared model endpoint)
- [x] Initial specialist task endpoint for all registered departments (draft-only; requires configured model for generated content)
- [ ] Real tool permissions, source citations, confidence scoring and evidence verification
- [ ] Business-scoped conversation memory

## Milestone 4 — product lifecycle automation
- [x] Initial lifecycle state transitions and approval-gated archive requests
- [ ] Seven-day evaluation scheduler after verified publication timestamp
- [ ] Evidence-based winner / retest / archive recommendations
- [ ] Block archive when orders, refunds or customer obligations remain open
- [ ] Never automatically unpublish or delete a live listing

## Milestone 5 — integrations and monitoring
- [ ] Official marketplace and POD supplier integrations after eligibility/policy checks
- [ ] Scheduled health checks and alerts
- [ ] SEO, niche and competitor research with source/date attribution
- [ ] Marketing campaign drafts and performance experiments
- [ ] Cloud deployment, authentication, HTTPS, persistent database and backups

## Non-negotiable controls
No autonomous spending, ads, payments, refunds, live price changes, publishing, or destructive actions. Require explicit owner approval and write an audit record. Never fabricate sales, views, clicks, supplier terms, trends or competitor metrics.
