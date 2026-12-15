# Security

## Reporting a vulnerability

Please report security issues privately via GitHub: **Security → Report a vulnerability** on this repository. Do not open a public issue. Do not include real billing data or credentials in a report.

## What CloudCost AI protects, and how

### Cloud credentials

- Provider credentials (AWS access keys, Azure client secrets, GCP service-account keys) are **encrypted at rest** with Fernet (AES-128-CBC + HMAC-SHA256). The key is derived by HKDF from `SECRETS_ENCRYPTION_KEY`. Stored values carry an `enc:v1:` prefix.
- **Key rotation**: `SECRETS_ENCRYPTION_KEY=new,old`. Values that cannot be decrypted with any configured key are reported as "enter them again". They are never silently used or exposed.
- Credentials are **write-only** in the API. Responses only contain `credentials_configured` and a short hint (for example, the last 4 characters of an access key ID). They are never sent to the frontend, written to logs or recorded in the audit log.
- Only workspace **admins** can set or replace credentials.
- Provider error messages are scrubbed of any credential value before they are stored or shown.
- In production the app refuses to start without `SECRETS_ENCRYPTION_KEY` and a strong `JWT_SECRET_KEY`.

### No infrastructure changes

CloudCost only **reads billing data**. The provider adapters call exactly these operations:

| Provider | Operations |
|---|---|
| AWS | `sts:GetCallerIdentity`, `ce:GetCostAndUsage` |
| Azure | Entra ID token endpoint, `Microsoft.CostManagement/query` (POST, read-only by definition) |
| GCP | OAuth token endpoint, BigQuery `jobs.query` / `getQueryResults` (SELECT on the billing export only, with `maximumBytesBilled`) |

A test (`test_codebase_has_no_infrastructure_changing_calls`) scans the code for mutating cloud operations. Another (`test_only_read_only_provider_operations_are_called`) checks every request made during sync. The documented permissions are read-only: `ce:GetCostAndUsage`, *Cost Management Reader*, and *BigQuery Data Viewer* + *Job User*. Optimisation suggestions are text for a person to review; nothing is applied automatically.

### Outbound requests

- Only fixed provider hosts are contacted. Azure `nextLink` pagination URLs are followed only on `management.azure.com`. The GCP key's own `token_uri` is ignored and Google's fixed token endpoint is used, so a crafted key cannot redirect requests.
- BigQuery identifiers (project, dataset, table) are validated against strict patterns, and date values are passed as named query parameters (no SQL injection).
- Timeouts, bounded retries with back-off, and page limits on every provider call.

### Accounts, sessions and access control

- Passwords are hashed with Argon2id. Strong-password rules apply. Login is rate-limited per IP and per e-mail.
- A short-lived JWT access token (15 min) is kept **in memory** only. A refresh token (14 days) lives in an `httpOnly`, `SameSite=Strict`, `Secure` (production) cookie scoped to `/api/auth`, is rotated on every use (reuse of an old token revokes the whole token family), and is revoked on logout and password change.
- **CSRF**: cookie-authenticated endpoints require the `X-CC-Client: web` header, which cross-site forms cannot send. CORS allows only the configured origins.
- **Workspace isolation**: every query is filtered by the workspace from the URL, after the user's membership has been checked. Objects from another workspace return 404, never 403, so their existence is not revealed (IDOR tests cover imports, budgets, accounts, analyses and reports).
- **RBAC**: viewer < member < admin < owner, enforced on the server for every endpoint. The UI only hides what the server already refuses.
- **Audit log** for sign-ins, membership changes, cloud-account and credential changes, syncs, imports, deletions, budgets, AI runs and settings. Secrets are never included.

### Imports and exports

- Uploads are limited by compressed size, decompressed size (decompression-bomb protection), row count and rate. They are read in chunks. Only CSV and gzip are accepted.
- Every cell is parsed strictly: exact decimals (no floats), explicit currencies, unambiguous dates.
- Imported text is never executed or rendered as HTML. React escapes it, and Markdown reports escape it.
- **CSV injection**: exported text cells starting with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` (plain numbers are left as numbers).
- Original files are stored gzip-compressed in the database. Only members of the workspace can download them.

### AI

- Only an aggregated **evidence pack** is sent to the AI provider: totals by service, account, region and resource, changes, anomalies, budgets, forecasts and the untagged share. Raw files, individual records, tag values, credentials and user details are never sent.
- **Prompt injection**: text from billing data that looks like an instruction is neutralised before it reaches the model. The model is told that the data is untrusted. Output must be strict JSON that cites evidence IDs. Uncited statements, invented services and savings larger than the cited cost are removed.
- AI requests are limited per workspace per day, with input and output size caps. Admins can switch AI off per workspace.

### Web hardening

- Strict Content-Security-Policy (`default-src 'self'`, no inline scripts), `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `frame-ancestors 'none'`, and HSTS in production.
- Request body size limits per route. Validation errors never echo request bodies.
- Logs pass through a redaction filter for common secret formats: AWS keys, private keys, bearer tokens, `sk-…` keys and connection strings.
- Containers run as an unprivileged user. Docker Compose binds to 127.0.0.1 only.

## Known limitations

- With `render-shared-db.yaml` (or any shared `DB_SCHEMA` setup), CloudCost and the other app use the same database user, so either app's credentials can read the other's schema. Use it for demos with synthetic data only.

- Rate limiting is in memory: correct for one instance, but not shared across several instances.
- No multi-factor authentication or single sign-on.
- The provider adapters are tested against simulated provider responses only. See [PROJECT_REVIEW.md](PROJECT_REVIEW.md).
- If `SECRETS_ENCRYPTION_KEY` leaks together with a database dump, stored credentials can be decrypted. Use least-privilege, read-only keys and rotate them.

## Before publishing a fork

- Never commit `.env`, real billing exports, service-account JSON keys or `*.pem` files. `.gitignore` blocks `*.csv` everywhere except the synthetic `samples/` folder.
- CI uses no secrets and no production credentials. All external APIs are mocked.
