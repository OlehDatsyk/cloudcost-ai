import { useQuery } from "@tanstack/react-query";
import { ArrowDownRight, ArrowUpRight } from "lucide-react";
import { Link } from "react-router";
import { CostTrendChart, ShareBar } from "@/components/charts";
import { CurrencyPicker, ErrorState, Money, MultiCurrencyNote, NeedsData, Spinner, Stat, Table } from "@/components/common";
import { Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Progress } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { money, pct, PROVIDER_LABEL, share, shortDate } from "@/lib/format";
import { qs, useDocumentTitle } from "@/lib/hooks";
import type { Breakdown, Overview as OverviewData } from "@/lib/types";
import { cn } from "@/lib/utils";

function BreakdownCard({ title, data, currency, label = (k: string) => k }: { title: string; data: Breakdown; currency: string; label?: (k: string) => string }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent className="px-2 pt-0">
        <Table>
          <tbody>
            {data.items.map((i) => (
              <tr key={i.key}>
                <td className="max-w-48 truncate" title={i.key}>
                  {label(i.key)}
                </td>
                <td className="w-24">
                  <ShareBar value={i.share_pct} />
                </td>
                <td className="w-16 whitespace-nowrap text-right text-xs text-muted-foreground tabular-nums">{share(i.share_pct)}</td>
                <td className="text-right">
                  <Money value={i.value} currency={currency} />
                </td>
              </tr>
            ))}
            {data.truncated && (
              <tr>
                <td className="text-muted-foreground">Other</td>
                <td />
                <td />
                <td className="text-right">
                  <Money value={data.other} currency={currency} />
                </td>
              </tr>
            )}
          </tbody>
        </Table>
      </CardContent>
    </Card>
  );
}

function OverviewBody({ currency }: { currency: string }) {
  const { id, path } = useWorkspace();
  const q = useQuery({ queryKey: ["overview", id, currency], queryFn: () => api<OverviewData>(path(`/costs/overview${qs({ currency })}`)) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const d = q.data!;
  const mtd = Number(d.month_to_date.net);
  const prev = Number(d.previous_month_same_days.net);
  const mtdChange = prev ? ((mtd - prev) / Math.abs(prev)) * 100 : null;
  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        Billing data from {shortDate(d.data_range.first)} to {shortDate(d.data_range.last)} (usage dates, UTC). Net cost = cost + credits and discounts + tax.
      </p>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label={`Month to date (to ${shortDate(d.data_range.last)})`}
          value={<Money value={d.month_to_date.net} currency={currency} />}
          hint={
            mtdChange === null ? (
              "No data for the same days last month"
            ) : (
              <span className={cn("inline-flex items-center gap-1", mtdChange > 0 ? "text-danger" : "text-success")}>
                {mtdChange > 0 ? <ArrowUpRight className="size-3" /> : <ArrowDownRight className="size-3" />}
                {pct(mtdChange)} vs the same days last month ({money(prev, currency)})
              </span>
            )
          }
        />
        <Stat label="Credits & discounts (month)" value={<Money value={d.month_to_date.discount} currency={currency} />} hint={`Tax: ${money(d.month_to_date.tax, currency)}`} />
        <Stat label="Refunds (month)" value={<Money value={d.month_to_date.refunds} currency={currency} />} hint="Included in net cost" />
        <Stat label="Billing records (month)" value={d.month_to_date.records.toLocaleString()} hint={`${d.currencies.length} currenc${d.currencies.length === 1 ? "y" : "ies"} in this workspace`} />
      </div>

      <div className="grid gap-6 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle className="text-base">Daily net cost · last 60 days</CardTitle>
          </CardHeader>
          <CardContent>
            <CostTrendChart data={d.daily} currency={currency} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle className="text-base">Budgets</CardTitle>
            <Link to="/app/budgets" className="text-sm text-accent hover:underline">
              Manage
            </Link>
          </CardHeader>
          <CardContent className="space-y-4">
            {d.budgets.length === 0 && <p className="text-sm text-muted-foreground">No {currency} budgets yet.</p>}
            {d.budgets.map((b) => (
              <div key={b.id}>
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span className="truncate font-medium">{b.name}</span>
                  <span className="tabular-nums text-muted-foreground">
                    {money(b.actual, currency)} / {money(b.amount, currency)}
                  </span>
                </div>
                <div className="mt-1.5">
                  <Progress value={b.consumed_pct / 100} tone={b.consumed_pct >= 100 ? "red" : b.consumed_pct >= 80 ? "amber" : "indigo"} label={`${b.name} consumed`} />
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {b.consumed_pct} % used in {b.month}
                  {b.projected && ` · projected ${money(b.projected, currency)}`}
                  {b.projected_overspend && <Badge tone="red" className="ml-1">over by {money(b.projected_overspend, currency)}</Badge>}
                </p>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Monthly net cost by provider</CardTitle>
        </CardHeader>
        <CardContent>
          <CostTrendChart data={d.monthly} currency={currency} height={240} />
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <BreakdownCard title={`By provider · ${shortDate(d.period.start)}–${shortDate(d.period.end)}`} data={d.by_provider} currency={currency} label={(k) => PROVIDER_LABEL[k] ?? k} />
        <BreakdownCard title="By service" data={d.by_service} currency={currency} />
        <BreakdownCard title="By region" data={d.by_region} currency={currency} />
        <BreakdownCard title="By account" data={d.by_account} currency={currency} />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Largest changes by service</CardTitle>
          {d.changes.method && <p className="text-xs text-muted-foreground">{d.changes.method}</p>}
        </CardHeader>
        <CardContent className="px-2 pt-0">
          <Table>
            <thead>
              <tr>
                <th>Service</th>
                <th className="!text-right">Previous</th>
                <th className="!text-right">Current</th>
                <th className="!text-right">Change</th>
              </tr>
            </thead>
            <tbody>
              {d.changes.items.map((c) => (
                <tr key={c.key}>
                  <td>
                    {c.key} {c.new && <Badge tone="blue">new</Badge>}
                  </td>
                  <td className="text-right">
                    <Money value={c.previous} currency={currency} />
                  </td>
                  <td className="text-right">
                    <Money value={c.current} currency={currency} />
                  </td>
                  <td className={cn("text-right tabular-nums", Number(c.change) > 0 ? "text-danger" : "text-success")}>
                    {Number(c.change) > 0 ? "+" : ""}
                    {money(c.change, currency)} {c.change_pct !== null && <span className="text-xs">({pct(c.change_pct)})</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}

export default function Overview() {
  useDocumentTitle("Overview");
  return (
    <>
      <PageHeader title="Overview" description="Your cloud spend from imported and synced billing records." actions={<CurrencyPicker />} />
      <MultiCurrencyNote />
      <NeedsData>{(currency) => <OverviewBody currency={currency} />}</NeedsData>
    </>
  );
}
