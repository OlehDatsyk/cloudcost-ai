# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.2] - 2026-12-15

### Added
- `DB_SCHEMA` setting and `render-shared-db.yaml`: CloudCost can share an existing free Render PostgreSQL with another app, in its own schema, so it deploys for $0 when the account's one free database is already in use.

### Fixed
- In production the app now refuses to start without `DATABASE_URL`, with a clear message, instead of trying the local development database (found during the first Render deploy).

## [1.0.0] - 2026-12-14

First public release.

### Added
- Workspaces with owner, admin, member and viewer roles, an audit log and usage counters.
- Billing imports (CSV and gzip) for AWS CUR (legacy and 2.0), Azure Cost Details, the GCP billing export, FOCUS 1.x and a CloudCost template. Includes format detection, exact decimals, explicit currencies and date orders, duplicate and overlap handling, restated-period replacement, the original file kept for audit, background processing and resume after a restart.
- Read-only provider connections: AWS Cost Explorer (SigV4), Azure Cost Management Query (Entra ID client credentials) and the GCP BigQuery billing export (service-account JWT). Credentials are encrypted, with key rotation.
- Dashboards: overview, cost explorer with filters, grouping and tags, service breakdown, largest changes and a record listing. Amounts are always shown in one currency at a time.
- Monthly budgets (all costs, provider, service or account) with thresholds, projected overspend, and alerts that explain their calculation.
- Anomaly detection with robust z-scores and weekday baselines. Detects new spend and handles missing days and monthly charges.
- Explainable forecasts (run rate or linear trend chosen by a held-out backtest, 80 % ranges, assumptions, disclaimer).
- AI analysis (Anthropic, OpenAI, Gemini) grounded in an evidence pack, with citation validation, savings bounds, prompt-injection neutralisation and a rule-based fallback.
- Reports: a Markdown summary plus CSV breakdowns, monthly figures and record exports with CSV-injection protection.
- React UI with accessible charts (a table view for every chart) and light and dark themes.
- Docker image, Docker Compose, a Render Blueprint (free plan), Start App scripts for Windows and macOS, and GitHub Actions CI.
- Synthetic sample files for every supported format.

### Fixed during the pre-release audit
- A budget alert whose data contained a date caused HTTP 500. Alert data is now JSON-encoded safely.
- A new service was reported as an anomaly for one day only, and monthly charges could be flagged every month. The anomaly detector was reworked.
- Provider error messages could include a submitted secret. Credential values are now scrubbed before errors are stored or shown.
- AI provider failures and invalid AI output returned HTTP 502. The app now falls back to the rule-based analysis with an explanation.
- Mypy and ruff findings, including an invalid formatter suppression comment.

### Verified
- 139 backend tests, 12 frontend tests, lint, type checks, bandit, migrations up/down/drift, production build.
- Docker smoke test: 24 of 24 checks passed.
- Live on Render's free plan (shared database, own schema) since 15 Dec 2026: smoke test 24 of 24 passed.
- Performance run with 200,000-row synthetic imports (see PROJECT_REVIEW.md).
- Not verified against real cloud accounts or real AI providers (simulated responses and fakes only).
