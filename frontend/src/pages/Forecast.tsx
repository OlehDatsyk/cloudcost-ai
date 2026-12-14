import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ForecastChart } from "@/components/charts";
import { CurrencyPicker, ErrorState, Money, MultiCurrencyNote, NeedsData, Spinner, Table } from "@/components/common";
import { Alert, Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Select } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { money, monthLabel, PROVIDER_LABEL, shortDate } from "@/lib/format";
import { qs, useDocumentTitle } from "@/lib/hooks";
import type { Forecast as ForecastData } from "@/lib/types";

const METHOD_LABEL: Record<string, string> = { run_rate: "Run rate", linear_trend: "Linear trend" };

function ForecastBody({ currency }: { currency: string }) {
  const { id, path } = useWorkspace();
  const options = useQuery({ queryKey: ["cost-options", id], queryFn: () => api<Record<string, string[]>>(path("/costs/options")) });
  const [months, setMonths] = useState("1");
  const [history, setHistory] = useState("90");
  const [method, setMethod] = useState("auto");
  const [service, setService] = useState("");
  const [provider, setProvider] = useState("");
  const params = { currency, months_ahead: months, history_days: history, method, service, provider };
  const q = useQuery({ queryKey: ["forecast", id, JSON.stringify(params)], queryFn: () => api<ForecastData>(path(`/forecast${qs(params)}`)) });
  const f = q.data;
  return (
    <>
      <Card className="mb-4 flex flex-wrap items-center gap-3 p-3 text-sm">
        <Select value={provider} onChange={(e) => setProvider(e.target.value)} className="w-auto" aria-label="Provider">
          <option value="">All providers</option>
          {(options.data?.provider ?? []).map((p) => (
            <option key={p} value={p}>
              {PROVIDER_LABEL[p] ?? p}
            </option>
          ))}
        </Select>
        <Select value={service} onChange={(e) => setService(e.target.value)} className="w-auto max-w-64" aria-label="Service">
          <option value="">All services</option>
          {(options.data?.service ?? []).map((s) => (
            <option key={s}>{s}</option>
          ))}
        </Select>
        <Select value={months} onChange={(e) => setMonths(e.target.value)} className="w-auto" aria-label="Horizon">
          <option value="0">To the end of this month</option>
          <option value="1">+1 month</option>
          <option value="2">+2 months</option>
          <option value="3">+3 months</option>
        </Select>
        <Select value={history} onChange={(e) => setHistory(e.target.value)} className="w-auto" aria-label="History">
          <option value="30">30 days of history</option>
          <option value="60">60 days of history</option>
          <option value="90">90 days of history</option>
          <option value="180">180 days of history</option>
        </Select>
        <Select value={method} onChange={(e) => setMethod(e.target.value)} className="w-auto" aria-label="Method">
          <option value="auto">Best method by backtest</option>
          <option value="run_rate">Run rate</option>
          <option value="linear_trend">Linear trend</option>
        </Select>
      </Card>
      {q.isLoading ? (
        <Spinner />
      ) : q.error ? (
        <ErrorState error={q.error} />
      ) : f && !f.available ? (
        <Alert tone="warning" title="No forecast for this selection">
          {f.reason}
        </Alert>
      ) : (
        f && (
          <div className="space-y-6">
            <Alert tone="warning">{f.disclaimer}</Alert>
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
              {f.months.map((m) => (
                <Card key={m.month} className="p-4">
                  <p className="text-sm text-muted-foreground">{monthLabel(m.month)} · estimate</p>
                  <p className="mt-1 text-2xl font-semibold tabular-nums">{money(m.estimate, currency)}</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    80 % range {money(m.lower, currency)} – {money(m.upper, currency)}
                  </p>
                  {Number(m.actual_to_date) !== 0 && (
                    <p className="mt-1 text-xs text-muted-foreground">
                      Actual so far <Money value={m.actual_to_date} currency={currency} /> (to {shortDate(m.actual_through)}) + {money(m.forecast_remaining, currency)} forecast for{" "}
                      {m.forecast_days} days
                    </p>
                  )}
                </Card>
              ))}
            </div>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">Daily cost and forecast</CardTitle>
              </CardHeader>
              <CardContent>
                <ForecastChart points={f.points} currency={currency} />
              </CardContent>
            </Card>
            <div className="grid gap-6 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">How this forecast was made</CardTitle>
                </CardHeader>
                <CardContent className="space-y-2 text-sm">
                  <p>
                    <Badge tone="blue">{METHOD_LABEL[f.method ?? ""] ?? f.method}</Badge> {f.method_description}
                  </p>
                  {f.history && (
                    <p className="text-muted-foreground">
                      History used: {shortDate(f.history.start)} – {shortDate(f.history.end)}, {f.history.days_with_data} days with data
                      {f.history.missing_days > 0 && `, ${f.history.missing_days} day(s) without data (excluded, not treated as zero)`}.
                    </p>
                  )}
                  <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
                    {(f.assumptions ?? []).map((a) => (
                      <li key={a}>{a}</li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Accuracy on held-out data</CardTitle>
                  {f.backtest?.available && (
                    <p className="text-xs text-muted-foreground">
                      Each method was fitted without the last {f.backtest.holdout_days} days of data and scored against them.
                    </p>
                  )}
                </CardHeader>
                <CardContent className="px-2 pt-0">
                  {!f.backtest?.available ? (
                    <p className="px-3 text-sm text-muted-foreground">{f.backtest?.reason}</p>
                  ) : (
                    <Table>
                      <thead>
                        <tr>
                          <th>Method</th>
                          <th className="!text-right">Mean daily error</th>
                          <th className="!text-right">Total error</th>
                          <th className="!text-right">Days inside 80 % range</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(f.backtest.scores ?? {}).map(([name, s]) => (
                          <tr key={name}>
                            <td>
                              {METHOD_LABEL[name] ?? name} {f.backtest?.best === name && <Badge tone="green">best</Badge>}
                            </td>
                            <td className="text-right tabular-nums">{money(s.mae_daily, currency)}</td>
                            <td className="text-right tabular-nums">{s.total_error_pct === null ? "—" : `${s.total_error_pct} %`}</td>
                            <td className="text-right tabular-nums">{s.interval_coverage_pct === null ? "—" : `${s.interval_coverage_pct} %`}</td>
                          </tr>
                        ))}
                      </tbody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        )
      )}
    </>
  );
}

export default function Forecast() {
  useDocumentTitle("Forecasting");
  return (
    <>
      <PageHeader title="Forecasting" description="Explainable projections of daily and monthly spend. Estimates, not bills." actions={<CurrencyPicker />} />
      <MultiCurrencyNote />
      <NeedsData>{(currency) => <ForecastBody currency={currency} />}</NeedsData>
    </>
  );
}
