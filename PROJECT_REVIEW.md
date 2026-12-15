# CloudCost AI: project review and audit

Review date: **14 December 2026**. Scope: financial correctness, provider integrations, security, anomaly detection, forecasting, AI reliability, performance, and readiness for GitHub and Render.

All conclusions below are based on automated tests, an end-to-end smoke test against the Docker image, a performance run, and a manual pass through the UI. Every test used **synthetic data only**. Nothing here claims accuracy or provider coverage beyond what was actually verified.

---

## 1. Financial correctness

| Topic | Implementation | Verified by |
|---|---|---|
| Decimals | Exact `Decimal` parsing; `NUMERIC(24,10)` in PostgreSQL; no floats on the money path. The decimal separator is `.`; thousands separators, currency symbols, NaN and infinity are rejected rather than guessed. | `test_decimal_parsing_is_exact`, `test_decimal_parsing_rejects_ambiguous_values`, `test_totals_and_breakdowns_are_exact`; the smoke test checks that the dashboard total equals the file's own sum to 4 dp (11,606.9304) |
| Currencies | Every record has an ISO 4217 code. A currency is never assumed (rows without one are rejected unless the user picks one for the upload). Amounts are **never summed across currencies and never converted**. Every query requires one currency, and budgets list what was excluded. | `test_currency_is_never_assumed`, `test_currencies_are_listed_and_never_combined`, `test_different_currencies_in_one_file_are_kept_apart`, `test_scoped_budgets_and_other_currencies` |
| Discounts, credits, refunds, tax | Net = cost + discount/credit (negative) + tax. AWS credit, refund, discount and tax line types; GCP `credits` arrays; FOCUS charge categories. A positive "credit" is kept as billed, with a warning. | `test_aws_cur_import_splits_credits_tax_and_refunds`, `test_gcp_export_import_sums_credits`, `test_positive_credits_are_kept_as_billed_with_a_warning` |
| Daily / monthly aggregation | SQL aggregation by usage date; inclusive date filters; month boundaries exact (28/29/30/31-day months). Missing days stay visible as gaps, not zeros. | `test_date_filters_are_inclusive_and_month_boundaries_exact`, `test_daily_series_keeps_missing_days_visible` |
| Time zones | Timestamps with a zone are converted to UTC dates; naive timestamps use the zone chosen for the upload. Slash dates need an explicit order (Azure files are read as MM/DD). | `test_timestamps_are_converted_to_utc_dates`, `test_slash_dates_require_an_explicit_order`, `test_azure_cost_details_import_reads_us_dates` |
| Duplicates | The same file (SHA-256) is refused. Identical lines from a second, overlapping file are skipped (identical lines *within* one file are kept, because they are separate charges). Overlaps that are not identical produce a warning. "Replace period" mode handles restated exports. An API sync replaces its own earlier records for the same dates. | `test_same_file_twice_is_refused`, `test_overlapping_files_skip_duplicate_lines_but_keep_identical_lines_within_a_file`, `test_restated_period_can_replace_earlier_records`, `test_sync_again_replaces_previous_api_records`, `test_csv_and_api_overlap_warning` |
| Provider formats | AWS CUR legacy, CUR 2.0, Azure Cost Details, GCP export, FOCUS, generic template; semicolon delimiters, BOM, gzip. | 1 import test per format + `samples/` files imported in `test_sample_imports_cleanly` |
| Atomicity | Each import runs in one transaction: a failed import leaves no partial data. Deleting an import removes exactly its records. | `test_bad_files_fail_cleanly`, `test_deleting_an_import_removes_its_records` |

**Fixed during the audit**
- A budget alert with a date in its data failed with HTTP 500 ("date is not JSON serializable"). Alert data is now JSON-encoded safely.

**Residual risks**
- Amortised Savings Plan and RI costs are taken as exported. CloudCost uses the unblended or billed cost columns and does not re-amortise.
- If a user imports two *different* exports of the same period in the default mode, totals are double-counted. A warning is shown, and the fix is to use "Replace them" or delete one import.

## 2. Cloud provider integration status

| Provider | API | Auth | Pagination / limits | Status |
|---|---|---|---|---|
| AWS | Cost Explorer `GetCostAndUsage` (DAILY, grouped by SERVICE + LINKED_ACCOUNT, UnblendedCost) | SigV4, implemented directly and checked against **the official AWS documentation test vector** | `NextPageToken`, max pages, throttling retries | **Implemented, tested with simulated responses only** |
| Azure | Cost Management Query (`ActualCost`, daily, grouped by service, location and charge type) | Entra ID client credentials | `nextLink` (host-checked), 429 retry with `Retry-After` | **Implemented, tested with simulated responses only** |
| GCP | BigQuery `jobs.query` on the billing export (SELECT only, named parameters, `maximumBytesBilled`) | Service-account JWT (RS256) | `pageToken`, job polling | **Implemented, tested with simulated responses only** |
| All | CSV import of the native export formats | — | — | **Fully tested** (unit, integration, smoke) |

What the tests cover: authentication failures (account marked as error; secret scrubbed from the message), throttling with retry, outages that fail after bounded retries, malformed data, range validation, the Azure `nextLink` host check, BigQuery identifier injection, and that only read-only operations are called.

**Not verified: none of the three adapters has been run against a real cloud account.** Before relying on API sync, connect a test account and compare one month's totals with the provider's console.

**Fixed during the audit**
- A provider error message could echo a submitted secret back into `last_error`. All credential values (8 characters or longer) are now scrubbed from provider errors before they are stored.

## 3. Security findings

| Area | Result |
|---|---|
| Credential encryption | Fernet + HKDF, rotation, tamper detection; plaintext never in the database, audit log or logs (`test_credentials_never_in_database_plaintext_audit_or_logs`) |
| Least privilege | Documented read-only roles; code scan for mutating operations; sync request log checked |
| Workspace isolation / IDOR | Every object lookup is filtered by workspace and returns 404 across workspaces (`test_workspaces_are_isolated`, smoke test) |
| RBAC | Server-side for every endpoint (`test_roles`) |
| Secrets in logs | Redaction filter (`test_redaction_of_common_secret_formats`) |
| SQL injection | ORM only; BigQuery named parameters plus identifier allowlist (`test_gcp_table_name_cannot_inject_sql`) |
| XSS | React escaping, strict CSP without inline scripts, Markdown escaping (`test_markdown_report_escapes_imported_text`) |
| CSRF | `SameSite=Strict` refresh cookie, custom header required, CORS allowlist |
| CSV injection | Exports neutralise formula prefixes (`test_csv_injection_is_neutralised`, `test_record_export_escapes_imported_formulas`) |
| Upload abuse | Size, decompressed size, rows, rate limit (`test_decompression_bomb_is_refused`, `test_file_type_and_size_limits`, `test_import_rate_limit`) |
| Rate limits | Login, register, refresh, password change, members, imports, syncs, verify, AI. Confirmed live: the 6th registration from one IP within an hour got HTTP 429. |
| Unintended infrastructure changes | **None.** The only outbound operations are listed in SECURITY.md and enforced by tests. |
| Static analysis | `bandit -ll`: no findings. `ruff` security rules (S) enabled. `pip-audit` and `npm audit` run in CI. |

No open high or medium findings. The remaining limitations are listed in SECURITY.md: in-memory rate limits, and no MFA or SSO.

## 4. Anomaly detection

Method: for each day and key (service, account, region or provider), a **robust z-score** = (actual − median) / (1.4826 × MAD). The baseline is the same weekday over the previous 4 weeks, or the previous 14 days with data when there are too few weekday points. A day is flagged only if **all** of these hold: |z| ≥ 3.5, |change| ≥ the workspace minimum amount, and |change| ≥ 20 %. Severity comes from z and the change in amount. Each result includes the period, previous (expected) and current values, the % change, the method text and the history length.

| Situation | Behaviour | Test |
|---|---|---|
| Normal fluctuation (±10 %) | not flagged | `test_normal_fluctuation_is_not_flagged` |
| Weekly / seasonal pattern (weekday vs weekend) | not flagged (same-weekday baseline) | `test_weekly_pattern_is_not_flagged` |
| Small absolute changes | ignored below the minimum amount | `test_small_absolute_changes_are_ignored` |
| Missing data | days without any billing data are *missing*, not zero; no false "drop" | `test_missing_days_are_not_treated_as_zero_spend` |
| Genuine drop to zero | flagged as a drop | `test_genuine_drop_to_zero_is_flagged` |
| New service | "new spend", reported once with its full span, only when enough history precedes it | `test_new_service_is_reported_as_new_spend` |
| Monthly fees (support, tax) | not flagged each month | `test_monthly_charge_is_not_flagged_every_month` |
| Small samples | keys with < 14 days of history are skipped and counted, not guessed | `test_short_history_is_skipped_not_guessed` |

On the synthetic sample, the detector finds the planted **EC2 spike** (5 Dec, high) and **new SageMaker spend** (from 2 Dec, high). It also reports a **medium "drop" for EC2 on 20 Nov**, caused by a £15 refund in the sample. That is correct for net cost, but a user may see it as a false positive. The explanation shows the refund's effect, and refunds can be excluded by filtering the charge type in the explorer.

**Fixed during the audit**
- New services were reported for only one day, and monthly charges would have been flagged every month. The detector now uses a 70-day lookback, treats a key as new only when enough observed days precede its first spend, starts each key's history at its first spend, and skips intermittent and monthly charges.

## 5. Forecasting quality

Two transparent methods: **run rate** (mean of the last 28 days with data, adjusted by weekday) and **linear trend** (least squares on the daily history, adjusted by weekday). In `auto` mode both are backtested on the **last 14 days, held out**, and the one with the lower mean daily error is used. The result includes an 80 % interval from the backtest residuals (clamped at ≥ 0), the history window used, missing days, the assumptions and a disclaimer ("an estimate, not a bill").

Held-out accuracy on the synthetic multi-cloud sample (GBP, 90 days of history):

| Method | Mean daily error | Daily MAPE | Total error over 14 days | Days inside the 80 % range |
|---|---|---|---|---|
| Run rate (chosen) | £28.30 | 16.7 % | −19.1 % | 78.6 % |
| Linear trend | £28.67 | 17.0 % | −19.5 % | 57.1 % |

The −19 % total error is expected and is shown to the user. The held-out fortnight contains the planted EC2 spike and the new SageMaker spend, which no history-based method can foresee. This is exactly why the UI shows the backtest and the range instead of a single "bill" figure. Tests cover flat history (run rate reproduces the known month total to within 1 unit), trending history (linear trend chosen), never-negative output, insufficient history (refused with a reason) and the backtest (`test_forecast_backtest_accuracy_on_held_out_data`). Forecasts are always in one currency.

## 6. AI reliability

| Risk | Control | Test |
|---|---|---|
| Unsupported savings claims | Savings must cite evidence and may not exceed the cited monthly cost; otherwise they are removed and the removal is shown | `test_invented_services_and_unsupported_savings_are_removed` |
| Invented resources or services | Names not present in the evidence are dropped | same |
| Uncited statements | Every point must cite valid evidence IDs (E1…En) | `test_ai_output_is_kept_only_where_it_cites_real_evidence` |
| Prompt injection in imported data | Instruction-like text in service names, tags and resource IDs is neutralised and counted; the system prompt marks the data as untrusted | `test_prompt_injection_in_billing_data_is_neutralised` |
| Invalid output | Strict JSON schema; if it is invalid → rule-based result with a note (no error page) | `test_invalid_ai_output_falls_back_to_rules` |
| Provider failures | Timeout or error → rule-based result with a note | `test_provider_timeout_falls_back` |
| Excessive tokens / cost | Input capped (`AI_MAX_INPUT_CHARS`), output capped, daily quota per workspace, per-user rate limit, workspace switch | `test_anthropic_request_shape_and_input_cap`, `test_quota_and_workspace_switch` |
| Automatic changes | None: suggestions are text, labelled "review with the resource owner" | code scan test |

**Fixed during the audit**
- An AI failure or invalid output returned HTTP 502. It now falls back to the rule-based analysis and explains why.

**Not verified: no real call to Anthropic, OpenAI or Gemini was made.** The request shapes are tested against mock transports and SDK fakes.

## 7. Performance

Measured against the Docker image on a Windows 11 laptop (one app container, `MAX_CONCURRENT_IMPORTS=2`), with synthetic data:

| Operation | Result |
|---|---|
| Import 200,000 rows (2.6 MB gzip CSV) | 79 s (≈ 2,500 rows/s), completed |
| Overlapping re-import of 200,000 rows | 80 s; overlap warning |
| Two concurrent 100,000-row imports (different workspaces) | both completed in 68 s |
| Overview / breakdown by resource / daily timeseries (200k rows) | 0.69 s / 0.37 s / 0.66 s |
| Anomaly detection (service) / forecast | 2.2 s / 0.08 s |
| Summary report / export of all 200k records (32 MB CSV, streamed) | 0.14 s / 12 s |
| Peak app container memory during all of the above | 372 MiB |

The Render Blueprint lowers the limits for the 512 MB free instance: one import at a time, 200k rows and 20 MB per file. Indexes cover (workspace, currency, usage_date) and the dedupe key. Record exports stream with server-side cursors.

## 8. Test results (14 Dec 2026)

| Suite | Result |
|---|---|
| Backend pytest: 139 tests | **139 passed** |
| ruff, ruff format, mypy (48 files), bandit | clean |
| Alembic up / down / up / check | OK, no drift |
| Frontend: ESLint, tsc, Vitest (12), Vite build | all pass |
| Docker Compose + smoke test (24 checks) | **24/24 passed** |
| Docker smoke test with `DB_SCHEMA=cloudcost` beside same-named tables | **24/24 passed** |
| Live Render deployment (https://cloudcost-ai-kn6q.onrender.com, 15 Dec 2026): smoke test | **24/24 passed**; HSTS, CSP and other security headers present |
| Manual UI pass (overview, anomalies, forecast, budgets/alerts, AI analysis, imports, accounts) | OK; one cosmetic fix (percentage wrapping) |

## 9. Limitations

1. Provider APIs (AWS, Azure, GCP) are verified only against simulated responses.
2. AI providers are verified only against fakes.
3. No currency conversion (by design). There is no combined multi-currency total.
4. No re-amortisation of commitments. Costs are taken as exported.
5. Single-instance design: in-memory rate limits, in-process import pool.
6. Alerts are in-app only (no e-mail or webhooks).
7. The free Render database expires after 30 days.

## 10. GitHub readiness

- Only synthetic data in `samples/` and `backend/tests/`. `.gitignore` blocks `.env*`, `*.csv` outside `samples/`, keys, logs and local databases.
- CI (`.github/workflows/ci.yml`) uses no secrets, has `contents: read` permission only, mocks all external APIs, and checks that `render.yaml` stays on free plans with no secret values.
- Required files: README, INSTRUCTION, PROJECT_REVIEW, CHANGELOG, SECURITY, LICENSE (MIT), `.env.example`, `render.yaml`, `docker-compose.yml`, `Dockerfile`, Start App scripts.
- A secret scan and a size check are run before the first push. Results are recorded in CHANGELOG.md.
