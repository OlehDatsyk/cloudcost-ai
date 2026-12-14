import { useQuery } from "@tanstack/react-query";
import { CircleCheck } from "lucide-react";
import { useState } from "react";
import { CurrencyPicker, ErrorState, Money, MultiCurrencyNote, NeedsData, SeverityBadge, Spinner } from "@/components/common";
import { Alert, Badge, Card, EmptyState, Input, PageHeader, Select } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { pct, shortDate } from "@/lib/format";
import { qs, useDocumentTitle } from "@/lib/hooks";
import type { AnomalyResult } from "@/lib/types";

const TYPE_LABEL = { spike: "Spike", drop: "Drop", new_spend: "New spend" } as const;

function AnomaliesBody({ currency }: { currency: string }) {
  const { id, path, workspace } = useWorkspace();
  const [dimension, setDimension] = useState("service");
  const [window, setWindow] = useState("30");
  const [minAmount, setMinAmount] = useState("");
  const params = { currency, dimension, window_days: window, min_amount: /^\d+(\.\d+)?$/.test(minAmount) ? minAmount : undefined };
  const q = useQuery({ queryKey: ["anomalies", id, JSON.stringify(params)], queryFn: () => api<AnomalyResult>(path(`/anomalies${qs(params)}`)) });
  const r = q.data;
  return (
    <>
      <Card className="mb-4 flex flex-wrap items-center gap-3 p-3 text-sm">
        <label className="flex items-center gap-2 text-muted-foreground">
          Per
          <Select value={dimension} onChange={(e) => setDimension(e.target.value)} className="w-auto" aria-label="Dimension">
            <option value="service">service</option>
            <option value="account">account</option>
            <option value="region">region</option>
            <option value="provider">provider</option>
          </Select>
        </label>
        <label className="flex items-center gap-2 text-muted-foreground">
          over the last
          <Select value={window} onChange={(e) => setWindow(e.target.value)} className="w-auto" aria-label="Window">
            <option value="14">14 days</option>
            <option value="30">30 days</option>
            <option value="60">60 days</option>
            <option value="90">90 days</option>
          </Select>
          of data
        </label>
        <label className="flex items-center gap-2 text-muted-foreground">
          minimum change
          <Input value={minAmount} onChange={(e) => setMinAmount(e.target.value)} placeholder={workspace.anomaly_min_amount} className="w-24" inputMode="decimal" aria-label="Minimum amount" />
          {currency}
        </label>
      </Card>
      {q.isLoading ? (
        <Spinner />
      ) : q.error ? (
        <ErrorState error={q.error} />
      ) : (
        r && (
          <>
            <Alert tone="info" className="mb-4" title="Method">
              Each day is compared with the median of the same weekday over the previous 4 weeks (or of the previous 14 days with data). A day is flagged only when it is at least{" "}
              {r.parameters.z_threshold} robust standard deviations (1.4826 × median absolute deviation) away, differs by at least {r.parameters.min_amount} {currency} and by at
              least {r.parameters.min_pct_change} %. Keys need {r.parameters.min_history_days} days of history. Days with no billing data at all are treated as missing, not as zero
              spend.
              {r.window && (
                <span className="mt-1 block text-xs">
                  Window {shortDate(r.window.start)} – {shortDate(r.window.end)} · {r.evaluated_keys} keys evaluated
                  {r.skipped_insufficient_history > 0 && ` · ${r.skipped_insufficient_history} skipped (too little history)`}
                  {r.missing_days.length > 0 && ` · ${r.missing_days.length} day(s) without any data`}
                </span>
              )}
            </Alert>
            {r.anomalies.length === 0 ? (
              <EmptyState icon={<CircleCheck />} title="No unusual spend found" description="Nothing in this window passed all three thresholds." />
            ) : (
              <div className="space-y-3">
                {r.anomalies.map((a) => (
                  <Card key={`${a.key}-${a.type}-${a.start}`} className="p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <SeverityBadge severity={a.severity} />
                          <Badge tone={a.type === "drop" ? "blue" : "amber"}>{TYPE_LABEL[a.type]}</Badge>
                          <span className="text-sm text-muted-foreground">
                            {shortDate(a.start)}
                            {a.days > 1 && ` – ${shortDate(a.end)} (${a.days} days)`}
                          </span>
                        </div>
                        <h3 className="mt-2 truncate font-medium" title={a.key}>
                          {a.key}
                        </h3>
                      </div>
                      <dl className="grid grid-cols-3 gap-4 text-right text-sm">
                        <div>
                          <dt className="text-xs text-muted-foreground">Expected</dt>
                          <dd>
                            <Money value={a.expected} currency={currency} />
                          </dd>
                        </div>
                        <div>
                          <dt className="text-xs text-muted-foreground">Actual</dt>
                          <dd className="font-medium">
                            <Money value={a.current} currency={currency} />
                          </dd>
                        </div>
                        <div>
                          <dt className="text-xs text-muted-foreground">Change</dt>
                          <dd className={Number(a.change) > 0 ? "text-danger" : "text-success"}>{a.change_pct === null ? "new" : pct(a.change_pct, 0)}</dd>
                        </div>
                      </dl>
                    </div>
                    <p className="mt-3 text-sm text-muted-foreground">{a.explanation}</p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Method: {a.method}
                      {a.z_score !== null && ` · robust z ${a.z_score}`} · {a.history_days} days of history
                    </p>
                  </Card>
                ))}
              </div>
            )}
          </>
        )
      )}
    </>
  );
}

export default function Anomalies() {
  useDocumentTitle("Anomaly detection");
  return (
    <>
      <PageHeader title="Anomaly detection" description="Unusual daily spend, found with transparent robust statistics. Every result shows its calculation." actions={<CurrencyPicker />} />
      <MultiCurrencyNote />
      <NeedsData>{(currency) => <AnomaliesBody currency={currency} />}</NeedsData>
    </>
  );
}
