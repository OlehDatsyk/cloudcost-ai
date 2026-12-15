# CloudCost AI: setup and usage

## 1. Run with Docker (recommended)

Requirements: Docker Desktop (Windows, macOS or Linux).

| How | Steps |
|---|---|
| Windows | Double-click **`Start App.bat`**. On the first run it creates `.env` with random secrets, builds the image, waits for the app, and opens the browser. |
| macOS | Double-click **`Start App (Mac).command`**. If macOS blocks it, right-click and choose Open the first time. |
| Manual | `cp .env.example .env`, then set `JWT_SECRET_KEY`, `SECRETS_ENCRYPTION_KEY` and `POSTGRES_PASSWORD` to long random values, then run `docker compose up -d --build`. |

The app runs at **http://localhost:8101** (change it with `CC_PORT` in `.env`). It binds to 127.0.0.1 only.

- Stop: `docker compose down`. Your data is kept in the `pgdata` volume.
- Delete all data: `docker compose down -v`.
- Logs: `docker compose logs -f app`.

> **Keep `SECRETS_ENCRYPTION_KEY`.** It encrypts stored cloud credentials. If you lose or change it, saved credentials can no longer be read and must be entered again. Billing data is not affected. To rotate the key, set `SECRETS_ENCRYPTION_KEY=new,old`: old values stay readable and are re-encrypted with the new key the next time they are saved.

## 2. First steps

1. **Create an account.** It gets its own workspace, and you are its owner.
2. **Billing imports → Import a billing file.** Try `samples/synthetic_multi_cloud_gbp.csv`. The format is detected from the column names.
3. Look at **Overview**, **Cost explorer** and **Service breakdown**. If the workspace has several currencies, choose one at the top right. Currencies are never mixed.
4. **Budgets & alerts → New budget.** For example, £3,000 for all costs with thresholds 50, 80 and 100. Alerts appear in the Alerts tab, each with its calculation.
5. **Anomaly detection** and **Forecasting** work as soon as there are about 14 days of history.
6. **AI analysis.** Without an AI key, the analyses are rule-based and labelled *Rule-based*.
7. **Settings** lets you invite members (viewer, member or admin), switch AI off for the workspace, set the minimum anomaly amount, and read the audit log.

### Roles

| Role | Can |
|---|---|
| viewer | See dashboards, budgets, alerts, anomalies, forecasts and analyses |
| member | + upload imports, sync accounts, create budgets, run analyses, export reports, download original import files |
| admin | + add, edit and delete cloud accounts and credentials, delete imports, manage members |
| owner | + delete the workspace, grant or remove admin and owner roles |

## 3. Billing file formats

| Format | Where to get it | Notes |
|---|---|---|
| AWS CUR (legacy) | Billing → Cost & Usage Reports (CSV) | `lineItem/UnblendedCost`. Credits and refunds are kept negative. Tax lines are recognised. |
| AWS CUR 2.0 / Data Exports | Billing → Data Exports (CSV) | `line_item_unblended_cost`, `line_item_line_item_type` |
| Azure Cost Details | Cost Management → Exports, or a Cost Details download | Dates like `03/04/2026` are read as **month/day** (Azure's format) only when the format is detected as Azure. Otherwise ambiguous dates are rejected unless you choose a date order. |
| GCP billing export | BigQuery export, saved as CSV | `cost`, `credits` (summed into the discount), `currency`, labels → tags |
| FOCUS 1.x | Any FOCUS-conformant export | `BilledCost`, `BillingCurrency`, `ChargeCategory` |
| CloudCost template | *Download the CloudCost template* on the imports page | `provider, account_id, service, usage_date, currency, cost, …` |

Import options:

- **Currency for rows without one**: used only when a row has no currency column value. Leave it empty to reject such rows. A currency is never assumed.
- **Time zone**: applied only to timestamps without a zone. Usage dates are stored as calendar dates.
- **If earlier imports cover the same dates**:
  - *Skip lines already imported* (default): identical lines are counted as duplicates. You get a warning if other lines overlap the same dates, so you notice double counting.
  - *Replace them*: use this for a restated or updated export. Existing records for the same provider, accounts and date range (from other imports) are removed first, in the same transaction.
- The **same file twice** (same SHA-256) is refused with a link to the first import.

Limits (configurable): 50 MB per file, 200 MB uncompressed, 500,000 rows. The Render Blueprint uses smaller limits: 20 MB, 60 MB and 200,000 rows.

## 4. Connecting cloud billing APIs (optional, read-only)

Credentials are entered in the app, per account (**Cloud accounts → Add account → Connect to the … API**). They are encrypted before they are stored, never returned by the API, and only an admin can change them. **CloudCost never needs, and never asks for, write permissions.**

### AWS: Cost Explorer

1. Create an IAM user, or a role with an access key, with this policy only:
   ```json
   {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "ce:GetCostAndUsage", "Resource": "*"}]}
   ```
2. In CloudCost, enter the access key ID and secret (and a session token if the key is temporary).
3. Click **Test connection**. It calls STS `GetCallerIdentity`, which is free and needs no permissions, to check that the key is valid. Missing `ce:GetCostAndUsage` permission only shows up in the first sync.

Note: **AWS charges USD 0.01 per Cost Explorer API request.** A sync makes one request per page (daily granularity, grouped by service and account). Use the management account to see costs for the whole AWS Organization.

### Azure: Cost Management Query API

1. Create an app registration (service principal) in Microsoft Entra ID and a client secret.
2. Assign it the built-in role **Cost Management Reader** on the subscription.
3. In CloudCost, enter the tenant ID, client ID, client secret and subscription ID.

### Google Cloud: BigQuery billing export

1. Enable **Cloud Billing export to BigQuery** (standard usage cost) in the billing account.
2. Create a service account with **BigQuery Data Viewer** on the export dataset and **BigQuery Job User** on the project that runs queries.
3. In CloudCost, enter the project, dataset and table (`gcp_billing_export_v1_…`), and paste the JSON key.

Note: BigQuery bills by bytes scanned. **Test connection** runs a free dry run that reports how many bytes a month-to-date query would scan. Every real query is capped by `maximumBytesBilled` = `GCP_MAXIMUM_BYTES_BILLED` (default 5 GiB): BigQuery refuses the query rather than scan more.

**Sync** reads daily costs for a date range of up to 93 days. A new sync of the same dates replaces that account's earlier API records, so restated costs are not counted twice. Provider errors are shown with any credential values removed.

> These adapters follow each provider's documented API and are tested against simulated responses only. Verify them against your own account before relying on them.

## 5. AI providers (optional)

Set **one** of these in `.env` (or in the Render environment) and restart:

```
ANTHROPIC_API_KEY=...   # model ANTHROPIC_MODEL (default claude-opus-5-5)
OPENAI_API_KEY=...      # model OPENAI_MODEL (default gpt-4.1-mini)
GEMINI_API_KEY=...      # model GEMINI_MODEL (default gemini-2.5-flash)
AI_PROVIDER=auto        # auto picks the first configured key; or anthropic | openai | gemini | none
```

Calls are billed by the provider. `AI_REQUESTS_PER_DAY_PER_WORKSPACE` (default 30) and `AI_MAX_INPUT_CHARS` / `AI_MAX_OUTPUT_TOKENS` keep costs bounded. Only aggregated billing evidence is sent to the provider: totals by service, account, region and resource, plus changes, anomalies, budgets and forecasts. Raw files and credentials are never sent. Admins can switch AI off per workspace in Settings.

## 6. Local development (without Docker for the app)

Requirements: Python 3.12+, Node 22+, and a PostgreSQL 15+ database.

```bash
# a throwaway database on port 5467
docker run -d --name cloudcost-testdb -e POSTGRES_USER=cloudcost -e POSTGRES_PASSWORD=cloudcost \
  -e POSTGRES_DB=cloudcost -p 127.0.0.1:5467:5432 postgres:17-alpine

cd backend
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:create_app --factory --reload       # http://localhost:8000/api/docs

cd ../frontend
npm install
npm run dev                                          # http://localhost:5173 (proxies /api to :8000)
```

### Checks

```bash
cd backend
ruff check . && ruff format --check . && mypy app && bandit -r app -ll -q
pytest -q                      # creates and migrates the database cloudcost_test on the same server
cd ../frontend
npm run lint && npm run typecheck && npm test && npm run build
# end-to-end against any running instance:
python backend/scripts/smoke_test.py http://localhost:8101
```

`TEST_DATABASE_URL` overrides the test database. Tests never touch the network: provider APIs, DNS and AI SDKs are replaced with fakes.

Regenerate the synthetic samples with `python backend/scripts/make_samples.py`.

## 7. Configuration reference

See [`.env.example`](.env.example) for every setting with comments. The most important ones:

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | development | `production` enforces strong secrets, secure cookies and HSTS |
| `DATABASE_URL` | local :5467 | PostgreSQL (`postgresql+psycopg://…`). `postgres://` URLs are accepted. |
| `JWT_SECRET_KEY` | — | Required in production, at least 32 characters |
| `SECRETS_ENCRYPTION_KEY` | — | Required in production; encrypts provider credentials |
| `FRONTEND_URL`, `BACKEND_URL`, `CORS_ORIGINS` | localhost | Origins. On Render they default to `RENDER_EXTERNAL_URL`. |
| `IMPORT_PROCESSING` | background | `inline` processes the import during the upload request |
| `MAX_IMPORT_BYTES` / `MAX_IMPORT_UNCOMPRESSED_BYTES` / `MAX_IMPORT_ROWS` | 50 MB / 200 MB / 500k | Import limits |
| `PROVIDER_MAX_SYNC_DAYS` | 93 | Largest sync range |
| `ANOMALY_Z_THRESHOLD`, `ANOMALY_MIN_PCT_CHANGE`, `ANOMALY_MIN_HISTORY_DAYS` | 3.5 / 20 / 14 | Anomaly sensitivity. The minimum amount is set per workspace. |
| `DB_SCHEMA` | empty | Put all CloudCost tables in this PostgreSQL schema, to share a database with another app |
| `REGISTRATION_ENABLED` | true | Set it to false to close sign-ups |

## 8. Deploying to Render (free plan)

1. Fork or push this repository to GitHub.
2. In Render: **New → Blueprint**, pick the repository, then **Apply**. `render.yaml` creates a free web service and a free PostgreSQL database, and generates `JWT_SECRET_KEY` and `SECRETS_ENCRYPTION_KEY`.
3. Optionally add an AI key under the service's **Environment** tab.
4. Check it: open `https://<service>.onrender.com/api/health/ready`, then run `python backend/scripts/smoke_test.py https://<service>.onrender.com`.

### Sharing an existing free Render database (`render-shared-db.yaml`)

Render allows one active free PostgreSQL per account. If it is already used by another app, `render-shared-db.yaml` puts CloudCost into that same database, in its own schema (`DB_SCHEMA=cloudcost`), so the two apps' tables never clash. Render fills in `DATABASE_URL` itself, so nobody types a password. Change `apiatlas-db` in the file to your database's name.

Trade-offs, acceptable for a $0 demo with synthetic data: both apps share the database's 1 GB, its connection limit and its 30-day free-tier expiry, and each app's credentials can reach the other's schema. For real billing data, give CloudCost its own database.

### With an external free database (Neon)

Render allows one free PostgreSQL per account. If yours is already in use, or you want data to outlive Render's 30-day free database, use `render-external-db.yaml` instead:

1. Create a free project at [neon.tech](https://neon.tech) (PostgreSQL 17, a region close to your Render region). In **Connect**, turn **off** "Connection pooling" and copy the **direct** connection string (`postgresql://…neon.tech/neondb?sslmode=require…`).
2. In Render: **New → Blueprint**, pick the repository, and set **Blueprint Path** to `render-external-db.yaml`.
3. Paste the connection string into `DATABASE_URL` when Render asks, then click **Deploy**. Migrations run automatically.

The direct (non-pooled) string is recommended because migrations and the app use session features that transaction poolers do not support. Neon Free suspends the database when idle; the app reconnects automatically. Its storage is 0.5 GB.

Free-plan limits: the service sleeps after 15 minutes idle (the first request then takes about a minute), and the free database expires after 30 days and holds 1 GB. Set `REGISTRATION_ENABLED=false` after creating your own account if the instance should stay private.

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| `Start App` says Docker is not running | Start Docker Desktop, wait until it is ready, and run the script again |
| Port 8101 in use | Set `CC_PORT=8102` in `.env` |
| Import "rejected: ambiguous date" | Choose *Month/day/year* or *Day/month/year* under "Dates like 03/04/2026 are" |
| Import "no currency" | The file has no currency column. Set *Currency for rows without one*. |
| Totals look doubled | Two overlapping exports were imported. Delete one import, or re-import the newer one with *Replace them*. |
| "Credentials can no longer be decrypted" | `SECRETS_ENCRYPTION_KEY` changed. Re-enter the credentials, or restore the old key. |
