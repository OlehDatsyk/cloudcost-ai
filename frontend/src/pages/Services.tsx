import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { CostTrendChart, ShareBar } from "@/components/charts";
import { CurrencyPicker, ErrorState, Money, MultiCurrencyNote, NeedsData, Spinner, Table } from "@/components/common";
import { Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Select } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { money, pct, share, shortDate } from "@/lib/format";
import { qs, useDocumentTitle } from "@/lib/hooks";
import type { Breakdown, CurrencyInfo, TimeSeries } from "@/lib/types";
import { cn } from "@/lib/utils";

const PERIODS = [
  { value: "30", label: "Last 30 days of data" },
  { value: "90", label: "Last 90 days of data" },
  { value: "month", label: "Latest month" },
];

function range(last: string, period: string): { start: string; end: string } {
  const end = new Date(`${last}T00:00:00Z`);
  const start = new Date(end);
  if (period === "month") start.setUTCDate(1);
  else start.setUTCDate(start.getUTCDate() - Number(period) + 1);
  return { start: start.toISOString().slice(0, 10), end: last };
}

function ServiceDetail({ currency, service, start, end }: { currency: string; service: string; start: string; end: string }) {
  const { id, path } = useWorkspace();
  const [dim, setDim] = useState("region");
  const base = { currency, service, start, end };
  const trend = useQuery({ queryKey: ["svc-trend", id, service, start, end, currency, dim], queryFn: () => api<TimeSeries>(path(`/costs/timeseries${qs({ ...base, group_by: dim, top: 5 })}`)) });
  const parts = useQuery({ queryKey: ["svc-parts", id, service, start, end, currency, dim], queryFn: () => api<Breakdown>(path(`/costs/breakdown${qs({ ...base, dimension: dim, limit: 15 })}`)) });
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="text-base">{service}</CardTitle>
        <Select value={dim} onChange={(e) => setDim(e.target.value)} className="w-auto" aria-label="Split by">
          <option value="region">By region</option>
          <option value="resource">By resource</option>
          <option value="account">By account</option>
          <option value="charge_type">By charge type</option>
        </Select>
      </CardHeader>
      <CardContent className="space-y-4">
        {trend.data ? <CostTrendChart data={trend.data} currency={currency} height={220} /> : <Spinner />}
        {parts.data && (
          <Table>
            <tbody>
              {parts.data.items.map((i) => (
                <tr key={i.key}>
                  <td className="max-w-64 truncate font-mono text-xs" title={i.key}>
                    {i.key}
                  </td>
                  <td className="whitespace-nowrap text-right text-xs text-muted-foreground">{share(i.share_pct)}</td>
                  <td className="text-right">
                    <Money value={i.value} currency={currency} />
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}

function ServicesBody({ currency }: { currency: string }) {
  const { id, path } = useWorkspace();
  const [period, setPeriod] = useState("30");
  const [selected, setSelected] = useState<string | null>(null);
  const currencies = useQuery({ queryKey: ["currencies", id], queryFn: () => api<CurrencyInfo[]>(path("/costs/currencies")) });
  const last = currencies.data?.find((c) => c.currency === currency)?.last_date;
  const r = last ? range(last, period) : null;
  const q = useQuery({
    queryKey: ["services", id, currency, r?.start, r?.end],
    queryFn: () => api<Breakdown>(path(`/costs/breakdown${qs({ currency, dimension: "service", limit: 200, ...r })}`)),
    enabled: !!r,
  });
  if (!r || q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} />;
  const b = q.data!;
  const current = selected ?? b.items[0]?.key ?? null;
  return (
    <div className="grid gap-6 xl:grid-cols-2">
      <Card>
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base">Services · {shortDate(r.start)} – {shortDate(r.end)}</CardTitle>
            {b.previous_period && (
              <p className="text-xs text-muted-foreground">
                Compared with {shortDate(b.previous_period.start)} – {shortDate(b.previous_period.end)}. Total {money(b.total, currency)}.
              </p>
            )}
          </div>
          <Select value={period} onChange={(e) => setPeriod(e.target.value)} className="w-auto" aria-label="Period">
            {PERIODS.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </Select>
        </CardHeader>
        <CardContent className="px-2 pt-0">
          <Table>
            <thead>
              <tr>
                <th>Service</th>
                <th>Share</th>
                <th className="!text-right">Net</th>
                <th className="!text-right">Change</th>
              </tr>
            </thead>
            <tbody>
              {b.items.map((i) => (
                <tr
                  key={i.key}
                  className={cn("cursor-pointer hover:bg-muted/60", current === i.key && "bg-accent/8")}
                  onClick={() => setSelected(i.key)}
                  tabIndex={0}
                  onKeyDown={(e) => e.key === "Enter" && setSelected(i.key)}
                  aria-selected={current === i.key}
                >
                  <td className="max-w-56 truncate" title={i.key}>
                    {i.key}
                  </td>
                  <td className="w-32">
                    <div className="flex items-center gap-2">
                      <ShareBar value={i.share_pct} />
                      <span className="w-12 whitespace-nowrap text-right text-xs text-muted-foreground tabular-nums">{share(i.share_pct)}</span>
                    </div>
                  </td>
                  <td className="text-right">
                    <Money value={i.value} currency={currency} />
                  </td>
                  <td className={cn("text-right text-xs tabular-nums", Number(i.change) > 0 ? "text-danger" : Number(i.change) < 0 ? "text-success" : "text-muted-foreground")}>
                    {i.change_pct === null ? Number(i.previous) === 0 ? <Badge tone="blue">new</Badge> : "—" : pct(i.change_pct)}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        </CardContent>
      </Card>
      {current && <ServiceDetail currency={currency} service={current} start={r.start} end={r.end} />}
    </div>
  );
}

export default function Services() {
  useDocumentTitle("Service breakdown");
  return (
    <>
      <PageHeader title="Service breakdown" description="Which services drive spend, how they changed, and where inside each service the cost sits." actions={<CurrencyPicker />} />
      <MultiCurrencyNote />
      <NeedsData>{(currency) => <ServicesBody currency={currency} />}</NeedsData>
    </>
  );
}
