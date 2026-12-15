# CloudCost AI

CloudCost AI is a cloud cost management app for AWS, Azure and Google Cloud. It imports billing exports, or syncs them from read-only provider APIs, and turns them into:

- cost dashboards
- budgets with explained alerts
- statistical anomaly detection
- explainable forecasts
- reports
- AI analysis that has to cite the billing data it is based on.

It **never changes cloud infrastructure**. It only reads billing data.

[![CI](https://github.com/OlehDatsyk/cloudcost-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/OlehDatsyk/cloudcost-ai/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue) ![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688) ![React 19](https://img.shields.io/badge/React-19-61dafb) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

**Live demo:** <https://cloudcost-ai-kn6q.onrender.com> (Render free plan: the first request after 15 idle minutes takes about a minute while it wakes up). Create an account and import `samples/synthetic_multi_cloud_gbp.csv`. Please upload synthetic data only.

> All data in this repository is **synthetic**. No real billing data, cloud credentials or account identifiers are included.

## What it does

| Area | What you get |
|---|---|
| **Workspaces** | Organisation workspaces with roles (owner, admin, member, viewer). Every query is scoped to the workspace, and members of one workspace can never see another's data. |
| **Billing imports** | CSV or `.csv.gz` uploads with automatic format detection: AWS CUR (legacy), AWS CUR 2.0 / Data Exports, Azure Cost Details, the GCP BigQuery billing export (as CSV), FOCUS 1.x, and a simple CloudCost template. Every import records its status, row counts, rejected rows with reasons, warnings, per-currency totals and the SHA-256 of the file. The original file is stored (gzip) so the import can be audited. |
| **Cloud accounts** | Read-only API connections: **AWS Cost Explorer** (`ce:GetCostAndUsage`), **Azure Cost Management Query** (role *Cost Management Reader*) and the **GCP BigQuery billing export** (*BigQuery Data Viewer* + *Job User*). Credentials are encrypted at rest, write-only, and never sent to the browser. An account without credentials is shown as *not connected*. |
| **Dashboards** | Overview, cost explorer (filters by provider, account, service, region, charge type and tag; grouped by any of them; daily or monthly), service breakdown, the largest changes, and every record with its source line. |
| **Money** | Every amount is an exact decimal with its own ISO 4217 currency. **Different currencies are never added together and never converted**: the UI shows one currency at a time and says what else exists. Net cost = cost + credits/discounts + tax. Refunds and credits stay negative. |
| **Budgets & alerts** | Monthly budgets for all costs, a provider, a service or an account, with % thresholds and projected-overspend alerts. Every alert lists the numbers and the calculation behind it. |
| **Anomaly detection** | A robust z-score (median and MAD) against the same weekday over the previous 4 weeks. A day must pass 3 thresholds at once (z ≥ 3.5, a minimum amount, and ≥ 20 %). It also detects new spend. Missing days are not treated as zero spend, and monthly fees are not flagged. Each result shows the method, history, expected and actual values, and severity. |
| **Forecasting** | Run-rate or linear trend with weekday effects, chosen by a backtest on held-out days. The result shows an 80 % range, the history used, the assumptions, the backtest scores, and a clear disclaimer that it is an estimate, not a bill. |
| **AI analysis** | Spend summaries, cost-change explanations, optimisation ideas, management reports and a billing glossary, using **Anthropic, OpenAI or Gemini**. The model only sees an evidence pack built from your data. Statements without valid evidence IDs, invented resources and savings above the cited cost are removed automatically. Without an AI key, or if the AI fails, the same analyses are computed by rules and labelled as such. |
| **Reports** | A Markdown summary, plus CSV breakdowns, monthly-by-service figures and all records, with exact decimals and protection against CSV formula injection. |

## Quick start (Docker, about 3 minutes)

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

- **Windows:** double-click `Start App.bat`.
- **macOS:** double-click `Start App (Mac).command`.
- **Any OS:**

  ```bash
  cp .env.example .env   # then set JWT_SECRET_KEY, SECRETS_ENCRYPTION_KEY and POSTGRES_PASSWORD
  docker compose up -d --build
  ```

Open <http://localhost:8101> and create an account. Then go to **Billing imports** and upload `samples/synthetic_multi_cloud_gbp.csv`. It contains 3 months of synthetic AWS, Azure and GCP costs, with a planted EC2 spike, new SageMaker spend, a monthly support fee with tax, and a refund.

Details, local development without Docker and all settings are in **[INSTRUCTION.md](INSTRUCTION.md)**.

## Architecture

```
React 19 + TypeScript + Vite + Tailwind 4 + Recharts   (served by FastAPI as static files)
        │  JWT access token in memory, refresh token in an httpOnly SameSite=Strict cookie, CSRF header
FastAPI (Python 3.12, Pydantic v2) ─ routers → services → analytics (pandas) / ingest / cloud adapters / AI
        │  SQLAlchemy 2 + Alembic
PostgreSQL 17  (NUMERIC(24,10) amounts, JSONB tags, per-workspace unique dedupe keys)
```

- **One process, no worker, no Redis.** Imports and syncs run in a small in-process thread pool. An import that was interrupted by a restart is resumed at startup.
- **Provider adapters** (`backend/app/cloud/`) implement AWS SigV4, the Azure client-credentials flow and Google service-account JWT signing directly with `httpx`, with pagination, retries with back-off, timeouts and page limits.
- **AI providers** (`backend/app/ai/`) share one interface. Output is strict JSON that is validated before anything is shown.

## Project layout

```
backend/   FastAPI app (app/), Alembic migrations, tests (139), scripts (smoke test, sample generator)
frontend/  React app (src/pages, src/components, src/lib), Vitest tests
samples/   synthetic billing files: generic multi-cloud, USD account, and one per provider format
docker/    container entrypoint (migrations, then uvicorn)
render.yaml (Render DB), render-shared-db.yaml (existing Render DB, own schema), render-external-db.yaml (e.g. Neon), docker-compose.yml, Dockerfile, .github/workflows/ci.yml
```

## Tests and checks

| Check | Result (14 Dec 2026) |
|---|---|
| Backend `pytest`: 139 tests (ingest 45, analytics 27, providers 22, AI 19, security 18, samples 8) | ✅ all pass |
| `ruff check`, `ruff format --check`, `mypy app` (48 files), `bandit -ll` | ✅ clean |
| Alembic upgrade → downgrade → upgrade → `alembic check` (no drift) | ✅ |
| Frontend ESLint, `tsc`, Vitest (12 tests), production build | ✅ |
| Docker Compose stack + `backend/scripts/smoke_test.py` (24 end-to-end checks) | ✅ 24/24 |

All cloud provider APIs and AI providers are **mocked** in tests: no network, no keys and no costs. See [PROJECT_REVIEW.md](PROJECT_REVIEW.md) for the full audit, including what has *not* been verified.

## Limitations (honest list)

- **Provider API connections are tested only against simulated responses**, built from each provider's documented request and response formats plus the official AWS SigV4 test vector. They have not been run against real AWS, Azure or GCP accounts. CSV import is the fully tested path.
- **AI analysis has been tested with fake providers only.** No real Anthropic, OpenAI or Gemini call has been made. Output validation and the rule-based fallback are tested.
- No currency conversion, by design. Multi-currency workspaces see one currency at a time.
- Amortised Savings Plan and Reserved Instance costs follow what the export contains. CloudCost does not re-amortise.
- Rate limits are in memory, which is correct for a single instance only.
- No e-mail notifications: alerts are shown in the app.

## Security

See [SECURITY.md](SECURITY.md). Briefly: Argon2 passwords, Fernet-encrypted provider credentials (key rotation supported), RBAC with workspace isolation, audit log, rate limits, secret redaction in logs and errors, strict CSP, CSRF protection, CSV injection protection, and read-only provider permissions only.

## License

[MIT](LICENSE)
