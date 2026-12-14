import { Bot, ChevronLeft, ChevronRight, CircleAlert, CircleCheck, CircleDashed, Loader2, Wand2, XCircle } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, EmptyState, Select } from "@/components/ui/primitives";
import { ApiError, errorMessage } from "@/lib/api";
import { exactMoney, money } from "@/lib/format";
import { useCurrency } from "@/lib/hooks";
import type { ImportStatus } from "@/lib/types";
import { cn, formatNumber } from "@/lib/utils";

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const notFound = error instanceof ApiError && error.status === 404;
  return (
    <Alert tone="error" title={notFound ? "Not found" : "Could not load this"}>
      <p>{errorMessage(error)}</p>
      {retry && !notFound && (
        <button className="mt-2 text-sm font-medium underline" onClick={retry}>
          Try again
        </button>
      )}
    </Alert>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-12 text-sm text-muted-foreground" role="status" aria-label={label}>
      <Loader2 className="size-5 animate-spin" aria-hidden />
    </div>
  );
}

/** An amount shown rounded, with the exact stored value as a tooltip. */
export function Money({ value, currency, className, compact }: { value: string | number | null | undefined; currency: string; className?: string; compact?: boolean }) {
  return (
    <span className={cn("tabular-nums", className)} title={typeof value === "string" ? exactMoney(value, currency) : undefined}>
      {money(value, currency, { compact })}
    </span>
  );
}

export function Stat({ label, value, hint, className }: { label: string; value: ReactNode; hint?: ReactNode; className?: string }) {
  return (
    <Card className={cn("p-4", className)}>
      <div className="text-sm text-muted-foreground">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-foreground">{value}</div>
      {hint && <div className="mt-1 text-xs text-muted-foreground">{hint}</div>}
    </Card>
  );
}

export function Pagination({ total, limit, offset, onChange }: { total: number; limit: number; offset: number; onChange: (offset: number) => void }) {
  if (total <= limit && offset === 0) return null;
  return (
    <div className="flex items-center justify-between gap-2 pt-3 text-sm text-muted-foreground">
      <span className="tabular-nums">
        {formatNumber(Math.min(offset + 1, total))}–{formatNumber(Math.min(offset + limit, total))} of {formatNumber(total)}
      </span>
      <div className="flex gap-1">
        <Button variant="outline" size="sm" disabled={offset <= 0} onClick={() => onChange(Math.max(0, offset - limit))} aria-label="Previous page">
          <ChevronLeft />
        </Button>
        <Button variant="outline" size="sm" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)} aria-label="Next page">
          <ChevronRight />
        </Button>
      </div>
    </div>
  );
}

/** Currency selector. Several currencies are never added together, so every view shows one at a time. */
export function CurrencyPicker() {
  const { currency, currencies, setCurrency } = useCurrency();
  if (currencies.length === 0) return null;
  if (currencies.length === 1)
    return (
      <Badge tone="neutral" title="All billing records in this workspace use this currency">
        {currency}
      </Badge>
    );
  return (
    <label className="flex items-center gap-2 text-sm text-muted-foreground">
      Currency
      <Select value={currency ?? ""} onChange={(e) => setCurrency(e.target.value)} className="w-28" aria-label="Currency">
        {currencies.map((c) => (
          <option key={c.currency} value={c.currency}>
            {c.currency} ({formatNumber(c.records)})
          </option>
        ))}
      </Select>
    </label>
  );
}

export function MultiCurrencyNote() {
  const { currencies, currency } = useCurrency();
  if (currencies.length < 2) return null;
  return (
    <Alert tone="info" className="mb-4">
      This workspace has billing data in {currencies.length} currencies ({currencies.map((c) => c.currency).join(", ")}). You are viewing {currency} only: amounts in
      different currencies are never added together or converted.
    </Alert>
  );
}

/** Wraps a cost page: waits for the currency list and shows the empty state when there is no billing data. */
export function NeedsData({ children }: { children: (currency: string) => ReactNode }) {
  const { currency, isLoading, error } = useCurrency();
  if (isLoading) return <Spinner />;
  if (error) return <ErrorState error={error} />;
  if (!currency)
    return (
      <EmptyState
        icon={<CircleDashed />}
        title="No billing data yet"
        description="Import a billing CSV (AWS Cost and Usage Report, Azure cost details, Google Cloud billing export, FOCUS or the CloudCost template) or sync a connected cloud account."
        action={
          <Button asChild>
            <Link to="/app/imports">Import billing data</Link>
          </Button>
        }
      />
    );
  return <>{children(currency)}</>;
}

const IMPORT_STATUS: Record<ImportStatus, { tone: "green" | "red" | "amber" | "neutral" | "blue"; label: string; icon: typeof CircleCheck }> = {
  pending: { tone: "neutral", label: "Queued", icon: CircleDashed },
  processing: { tone: "blue", label: "Processing", icon: Loader2 },
  completed: { tone: "green", label: "Completed", icon: CircleCheck },
  completed_with_errors: { tone: "amber", label: "Completed with errors", icon: CircleAlert },
  failed: { tone: "red", label: "Failed", icon: XCircle },
};

export function ImportStatusBadge({ status }: { status: ImportStatus }) {
  const s = IMPORT_STATUS[status] ?? IMPORT_STATUS.pending;
  return (
    <Badge tone={s.tone}>
      <s.icon className={cn(status === "processing" && "animate-spin")} aria-hidden /> {s.label}
    </Badge>
  );
}

export function SeverityBadge({ severity }: { severity: "low" | "medium" | "high" }) {
  return (
    <Badge tone={severity === "high" ? "red" : severity === "medium" ? "amber" : "neutral"} className="capitalize">
      {severity}
    </Badge>
  );
}

/** Content written by an AI model or by rules: a suggestion to review, never a fact. */
export function SourceLabel({ source, provider }: { source: "ai" | "rules" | string; provider?: string | null }) {
  return source === "ai" ? (
    <Badge tone="amber" title="Generated by an AI model from your billing evidence and validated against it. It can still be wrong: check before acting.">
      <Bot aria-hidden /> AI-generated{provider ? ` (${provider})` : ""}
    </Badge>
  ) : (
    <Badge tone="blue" title="Computed by rules directly from your billing records. No AI was used.">
      <Wand2 aria-hidden /> Rule-based
    </Badge>
  );
}

export function Table({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("overflow-x-auto", className)}>
      <table className="w-full text-sm [&_td]:px-3 [&_td]:py-2 [&_th]:px-3 [&_th]:py-2 [&_th]:text-left [&_th]:text-xs [&_th]:font-medium [&_th]:text-muted-foreground [&_tbody_tr]:border-t [&_tbody_tr]:border-border">
        {children}
      </table>
    </div>
  );
}
