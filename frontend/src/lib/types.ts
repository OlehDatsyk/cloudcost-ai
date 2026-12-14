/** API types. Money is always an exact decimal string plus an ISO 4217 currency code. */

export type Role = "owner" | "admin" | "member" | "viewer";
export type Money = string;
export type Provider = "aws" | "azure" | "gcp";

export interface User {
  id: string;
  email: string;
  full_name: string;
  last_workspace_id: string | null;
  created_at?: string;
}

export interface Workspace {
  id: string;
  name: string;
  role: Role;
  ai_enabled: boolean;
  anomaly_min_amount: Money;
  created_at: string;
}

export interface Member {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  created_at: string;
}

export interface Paged<T> {
  total: number;
  items: T[];
}

export interface AuditEvent {
  id: string;
  action: string;
  actor: string | null;
  target_type: string;
  target_id: string;
  details: Record<string, unknown>;
  ip_address: string;
  created_at: string;
}

export interface FieldSpec {
  name: string;
  label: string;
  secret?: boolean;
  required: boolean;
  multiline?: boolean;
  help: string;
}

export interface ProviderInfo {
  provider: Provider;
  label: string;
  api: string;
  credential_fields: FieldSpec[];
  setting_fields: FieldSpec[];
  permissions: { summary: string; policy?: unknown; roles?: string[]; oauth_scope?: string; role?: string; scope?: string };
  cost_note: string;
  detail_note: string;
  verification: string;
}

export interface Meta {
  ai: { configured: boolean; provider: string | null; model: string | null; available_providers: string[]; message: string };
  ai_tasks: string[];
  providers: ProviderInfo[];
  import_formats: { name: string; label: string; provider: string | null }[];
  generic_columns: string[];
  charge_types: string[];
  budget_scopes: string[];
  limits: { max_import_bytes: number; max_import_rows: number; max_sync_days: number; ai_requests_per_day: number; import_processing: string };
  anomaly_defaults: { z_threshold: number; min_pct_change: number; min_history_days: number };
}

export interface CloudAccount {
  id: string;
  provider: Provider;
  name: string;
  external_id: string;
  connection_type: "manual" | "api";
  status: "manual" | "not_connected" | "connected" | "error";
  settings: Record<string, string>;
  credentials_configured: boolean;
  credentials_hint: string;
  credentials_updated_at: string | null;
  last_verified_at: string | null;
  last_sync_at: string | null;
  last_error: string;
  created_at: string;
  imports?: BillingImport[];
}

export interface CurrencyTotals {
  cost: Money;
  discount: Money;
  tax: Money;
  net: Money;
  records: number;
}

export type ImportStatus = "pending" | "processing" | "completed" | "completed_with_errors" | "failed";

export interface BillingImport {
  id: string;
  cloud_account_id: string | null;
  source: "csv" | "api";
  provider: string;
  detected_format: string;
  filename: string;
  sha256: string;
  size_bytes: number;
  status: ImportStatus;
  rows_total: number;
  rows_imported: number;
  rows_duplicate: number;
  rows_rejected: number;
  rows_skipped: number;
  totals: Record<string, CurrencyTotals>;
  period_start: string | null;
  period_end: string | null;
  error_message: string;
  warnings: string[];
  created_by: string | null;
  created_at: string;
  completed_at: string | null;
  errors?: { row: number; message: string; column?: string }[];
  options?: Record<string, unknown>;
}

export interface CurrencyInfo {
  currency: string;
  records: number;
  net: Money;
  first_date: string;
  last_date: string;
}

export interface Totals {
  currency: string;
  records: number;
  gross: Money;
  discount: Money;
  tax: Money;
  refunds: Money;
  net: Money;
  first_date: string | null;
  last_date: string | null;
}

export interface BreakdownItem {
  key: string;
  value: Money;
  records: number;
  share_pct: number | null;
  previous?: Money;
  change?: Money;
  change_pct?: number | null;
}

export interface Breakdown {
  dimension: string;
  metric: string;
  currency: string;
  total: Money;
  items: BreakdownItem[];
  other: Money;
  truncated: boolean;
  previous_period: { start: string; end: string } | null;
}

export interface TimeSeries {
  currency: string;
  granularity: "day" | "month";
  metric: string;
  series: string[];
  points: ({ period: string } & Record<string, string>)[];
}

export interface Changes {
  currency: string;
  dimension?: string;
  current: { start: string; end: string } | null;
  previous: { start: string; end: string } | null;
  items: { key: string; current: Money; previous: Money; change: Money; change_pct: number | null; new: boolean }[];
  method?: string;
}

export interface BudgetStatus {
  budget_id: string;
  month: string;
  currency: string;
  amount: Money;
  actual: Money;
  consumed_pct: number;
  data_through: string | null;
  remaining_days: number | null;
  projected: Money | null;
  projected_lower: Money | null;
  projected_upper: Money | null;
  projected_pct: number | null;
  projected_overspend: Money | null;
  projection_method: string;
  thresholds_crossed: number[];
  excluded_other_currencies: { currency: string; records: number }[];
  explanation: string[];
}

export interface Budget {
  id: string;
  name: string;
  scope_type: "total" | "provider" | "service" | "account";
  scope_value: string;
  currency: string;
  amount: Money;
  thresholds: number[];
  alert_on_forecast: boolean;
  created_at: string;
  updated_at: string;
  status: BudgetStatus;
}

export interface Overview {
  empty?: boolean;
  message?: string;
  currency: string;
  data_range: { first: string; last: string };
  period: { start: string; end: string };
  totals: Totals;
  month_to_date: Totals;
  previous_month_same_days: Totals;
  by_provider: Breakdown;
  by_service: Breakdown;
  by_region: Breakdown;
  by_account: Breakdown;
  daily: TimeSeries;
  monthly: TimeSeries;
  changes: Changes;
  budgets: (BudgetStatus & { id: string; name: string })[];
  currencies: CurrencyInfo[];
}

export interface CostAlert {
  id: string;
  budget_id: string | null;
  kind: "budget_threshold" | "budget_forecast" | "anomaly";
  period: string;
  severity: "low" | "medium" | "high";
  title: string;
  explanation: string;
  data: Record<string, unknown>;
  status: "open" | "acknowledged";
  created_at: string;
}

export interface Anomaly {
  key: string;
  dimension: string;
  type: "spike" | "drop" | "new_spend";
  start: string;
  end: string;
  days: number;
  current: Money;
  expected: Money;
  change: Money;
  change_pct: number | null;
  z_score: number | null;
  severity: "low" | "medium" | "high";
  method: string;
  history_days: number;
  currency: string;
  explanation: string;
}

export interface AnomalyResult {
  empty?: boolean;
  currency: string;
  dimension: string;
  parameters: { window_days: number; z_threshold: number; min_amount: Money; min_pct_change: number; min_history_days: number };
  anomalies: Anomaly[];
  evaluated_keys: number;
  skipped_insufficient_history: number;
  missing_days: string[];
  window: { start: string; end: string } | null;
  note?: string;
}

export interface ForecastPoint {
  date: string;
  actual: number | null;
  forecast: number | null;
  lower: number | null;
  upper: number | null;
}

export interface ForecastMonth {
  month: string;
  actual_to_date: Money;
  actual_through: string | null;
  forecast_remaining: number;
  estimate: number;
  lower: number;
  upper: number;
  forecast_days: number;
}

export interface BacktestScore {
  mae_daily: number;
  mape_daily_pct: number | null;
  total_error_pct: number | null;
  interval_coverage_pct: number | null;
}

export interface Forecast {
  empty?: boolean;
  available: boolean;
  reason?: string;
  currency: string;
  disclaimer: string;
  method?: string;
  method_description?: string;
  history?: { start: string; end: string; days_with_data: number; missing_days: number };
  horizon?: { start: string; end: string };
  backtest?: { available: boolean; reason?: string; holdout_days?: number; scores?: Record<string, BacktestScore>; best?: string };
  assumptions?: string[];
  points: ForecastPoint[];
  months: ForecastMonth[];
}

export interface EvidenceItem {
  id: string;
  type: string;
  [key: string]: unknown;
}

export interface Cited {
  text: string;
  evidence: string[];
}

export interface Recommendation {
  title: string;
  category: string;
  finding: string;
  suggestion: string;
  evidence: string[];
  services: string[];
  resources: string[];
  estimated_monthly_savings: Money | null;
  savings_currency: string | null;
  savings_basis: string;
  confidence: "low" | "medium" | "high";
  requires_human_review: boolean;
}

export interface AnalysisOutput {
  headline?: string;
  summary?: string;
  key_points?: Cited[];
  explanation?: string;
  drivers?: Cited[];
  caveats?: string[];
  items?: Recommendation[];
  notes?: string;
  title?: string;
  executive_summary?: string;
  sections?: { heading: string; body: string; evidence: string[] }[];
  risks?: string[];
  next_steps?: string[];
  term?: string;
  related_terms?: string[];
  providers?: string[];
}

export interface Analysis {
  id: string;
  task: "summary" | "explain_change" | "recommendations" | "management_report" | "glossary";
  title: string;
  params: { currency?: string | null; days?: number; focus?: string | null; use_ai?: boolean };
  source: "ai" | "rules";
  provider: string | null;
  model: string | null;
  created_by: string | null;
  created_at: string;
  output?: AnalysisOutput;
  evidence?: { currency: string; period: Record<string, unknown>; items: EvidenceItem[] };
  validation?: {
    dropped: { text: string; reason: string }[];
    savings_removed: { text: string; reason: string }[];
    note?: string;
    ai_failed?: boolean;
    flagged_texts?: number;
    evidence_items_omitted_for_length?: number;
  };
  input_chars?: number;
}

export interface AIStatus {
  configured: boolean;
  provider: string | null;
  model: string | null;
  message: string;
  workspace_enabled: boolean;
  requests_today: number;
  requests_per_day: number;
}
