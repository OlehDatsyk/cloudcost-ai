import { useQuery } from "@tanstack/react-query";
import { Download, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { CostTrendChart, ShareBar } from "@/components/charts";
import { CurrencyPicker, ErrorState, Money, MultiCurrencyNote, NeedsData, Pagination, Spinner, Stat, Table } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardHeader, CardTitle, Input, PageHeader, Select } from "@/components/ui/primitives";
import { api, downloadFile, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { money, pct, PROVIDER_LABEL, share, shortDate } from "@/lib/format";
import { qs, useDocumentTitle } from "@/lib/hooks";
import type { Breakdown, Paged, TimeSeries, Totals } from "@/lib/types";

export interface CostFilters {
  start: string;
  end: string;
  provider: string;
  service: string;
  account: string;
  region: string;
  charge_type: string;
  tag_key: string;
  tag_value: string;
}

export const EMPTY_FILTERS: CostFilters = { start: "", end: "", provider: "", service: "", account: "", region: "", charge_type: "", tag_key: "", tag_value: "" };

interface RecordRow {
  id: number;
  provider: string;
  account_id: string;
  account_name: string;
  service: string;
  resource_id: string;
  region: string;
  usage_date: string;
  usage_quantity: string | null;
  unit: string;
  currency: string;
  cost: string;
  discount: string;
  tax: string;
  net: string;
  charge_type: string;
  tags: Record<string, string>;
}

const DIMENSIONS = [
  { value: "service", label: "Service" },
  { value: "provider", label: "Provider" },
  { value: "account", label: "Account" },
  { value: "region", label: "Region" },
  { value: "charge_type", label: "Charge type" },
  { value: "resource", label: "Resource" },
];

/** Filter bar shared by the explorer and the service breakdown. */
export function FilterBar({ value, onChange }: { value: CostFilters; onChange: (f: CostFilters) => void }) {
  const { id, path } = useWorkspace();
  const options = useQuery({ queryKey: ["cost-options", id], queryFn: () => api<Record<string, string[]>>(path("/costs/options")), staleTime: 60_000 });
  const set = (k: keyof CostFilters, v: string) => onChange({ ...value, [k]: v });
  const o = options.data ?? {};
  const active = Object.values(value).some(Boolean);
  const select = (k: keyof CostFilters, label: string, list: string[] | undefined, fmt: (v: string) => string = (v) => v) => (
    <Select value={value[k]} onChange={(e) => set(k, e.target.value)} aria-label={label} className="w-auto min-w-32">
      <option value="">All {label.toLowerCase()}s</option>
      {(list ?? []).map((v) => (
        <option key={v} value={v}>
          {fmt(v)}
        </option>
      ))}
    </Select>
  );
  return (
    <Card className="mb-6 flex flex-wrap items-center gap-2 p-3">
      <label className="flex items-center gap-1 text-sm text-muted-foreground">
        From
        <Input type="date" value={value.start} onChange={(e) => set("start", e.target.value)} className="w-auto" aria-label="Start date" />
      </label>
      <label className="flex items-center gap-1 text-sm text-muted-foreground">
        to
        <Input type="date" value={value.end} onChange={(e) => set("end", e.target.value)} className="w-auto" aria-label="End date" />
      </label>
      {select("provider", "Provider", o.provider, (v) => PROVIDER_LABEL[v] ?? v)}
      {select("service", "Service", o.service)}
      {select("account", "Account", o.account)}
      {select("region", "Region", o.region)}
      {select("charge_type", "Charge type", o.charge_type)}
      {(o.tag_keys ?? []).length > 0 && (
        <>
          <Select value={value.tag_key} onChange={(e) => onChange({ ...value, tag_key: e.target.value, tag_value: "" })} aria-label="Tag key" className="w-auto">
            <option value="">Any tag</option>
            {o.tag_keys.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </Select>
          {value.tag_key && <Input placeholder="Tag value (empty = has tag)" value={value.tag_value} onChange={(e) => set("tag_value", e.target.value)} className="w-48" aria-label="Tag value" />}
        </>
      )}
      {active && (
        <Button variant="ghost" size="sm" onClick={() => onChange(EMPTY_FILTERS)}>
          <X /> Clear
        </Button>
      )}
    </Card>
  );
}

function ExplorerBody({ currency }: { currency: string }) {
  const { id, path, can } = useWorkspace();
  const [filters, setFilters] = useState<CostFilters>(EMPTY_FILTERS);
  const [dimension, setDimension] = useState("service");
  const [granularity, setGranularity] = useState<"day" | "month">("day");
  const [offset, setOffset] = useState(0);
  const params = { currency, ...filters };
  const key = ["explorer", id, JSON.stringify(params)];
  const totals = useQuery({ queryKey: [...key, "totals"], queryFn: () => api<Totals>(path(`/costs/summary${qs(params)}`)) });
  const series = useQuery({
    queryKey: [...key, "series", dimension, granularity],
    queryFn: () => api<TimeSeries>(path(`/costs/timeseries${qs({ ...params, granularity, group_by: dimension, top: 6 })}`)),
  });
  const breakdown = useQuery({ queryKey: [...key, "breakdown", dimension], queryFn: () => api<Breakdown>(path(`/costs/breakdown${qs({ ...params, dimension, limit: 50 })}`)) });
  const records = useQuery({
    queryKey: [...key, "records", offset],
    queryFn: () => api<Paged<RecordRow>>(path(`/costs/records${qs({ ...params, limit: 25, offset })}`)),
  });
  const changeFilters = (f: CostFilters) => {
    setFilters(f);
    setOffset(0);
  };
  const exportCsv = async () => {
    try {
      await downloadFile(path(`/reports/records.csv${qs(params)}`), "cloudcost_records.csv");
    } catch (e) {
      toast.error(errorMessage(e));
    }
  };
  const t = totals.data;
  return (
    <>
      <FilterBar value={filters} onChange={changeFilters} />
      {totals.error ? (
        <ErrorState error={totals.error} />
      ) : (
        <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label="Net cost" value={t ? <Money value={t.net} currency={currency} /> : "…"} hint={t?.first_date ? `${shortDate(t.first_date)} – ${shortDate(t.last_date)}` : "No records match"} />
          <Stat label="Cost before credits" value={t ? <Money value={t.gross} currency={currency} /> : "…"} hint={t ? `Refunds ${money(t.refunds, currency)}` : undefined} />
          <Stat label="Credits & discounts" value={t ? <Money value={t.discount} currency={currency} /> : "…"} />
          <Stat label="Tax" value={t ? <Money value={t.tax} currency={currency} /> : "…"} hint={t ? `${t.records.toLocaleString()} records` : undefined} />
        </div>
      )}
      <Card className="mb-6">
        <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">Net cost over time</CardTitle>
          <div className="flex gap-2">
            <Select value={dimension} onChange={(e) => setDimension(e.target.value)} aria-label="Group by" className="w-auto">
              {DIMENSIONS.map((d) => (
                <option key={d.value} value={d.value}>
                  By {d.label.toLowerCase()}
                </option>
              ))}
            </Select>
            <Select value={granularity} onChange={(e) => setGranularity(e.target.value as "day" | "month")} aria-label="Granularity" className="w-auto">
              <option value="day">Daily</option>
              <option value="month">Monthly</option>
            </Select>
          </div>
        </CardHeader>
        <CardContent>{series.isLoading ? <Spinner /> : series.data ? <CostTrendChart data={series.data} currency={currency} height={300} /> : <ErrorState error={series.error} />}</CardContent>
      </Card>
      <div className="grid gap-6 xl:grid-cols-5">
        <Card className="xl:col-span-2">
          <CardHeader>
            <CardTitle className="text-base">By {DIMENSIONS.find((d) => d.value === dimension)?.label.toLowerCase()}</CardTitle>
            {breakdown.data?.previous_period && (
              <p className="text-xs text-muted-foreground">
                Change compared with {shortDate(breakdown.data.previous_period.start)} – {shortDate(breakdown.data.previous_period.end)}
              </p>
            )}
          </CardHeader>
          <CardContent className="px-2 pt-0">
            {breakdown.data && (
              <Table>
                <tbody>
                  {breakdown.data.items.map((i) => (
                    <tr key={i.key}>
                      <td className="max-w-44 truncate" title={i.key}>
                        {dimension === "provider" ? (PROVIDER_LABEL[i.key] ?? i.key) : i.key}
                      </td>
                      <td className="w-20">
                        <ShareBar value={i.share_pct} />
                      </td>
                      <td className="whitespace-nowrap text-right text-xs text-muted-foreground tabular-nums">{share(i.share_pct)}</td>
                      <td className="text-right">
                        <Money value={i.value} currency={currency} />
                        {i.change_pct !== undefined && <div className="text-xs text-muted-foreground">{i.change_pct === null ? (Number(i.previous) === 0 ? "new" : "—") : pct(i.change_pct)}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </CardContent>
        </Card>
        <Card className="xl:col-span-3">
          <CardHeader className="flex-row items-center justify-between">
            <CardTitle className="text-base">Billing records</CardTitle>
            {can("member") && (
              <Button variant="outline" size="sm" onClick={exportCsv}>
                <Download /> Export CSV
              </Button>
            )}
          </CardHeader>
          <CardContent className="px-2 pt-0">
            {records.data && (
              <>
                <Table>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Service</th>
                      <th>Account / region</th>
                      <th>Type</th>
                      <th className="!text-right">Net</th>
                    </tr>
                  </thead>
                  <tbody>
                    {records.data.items.map((r) => (
                      <tr key={r.id}>
                        <td className="whitespace-nowrap">{r.usage_date}</td>
                        <td className="max-w-56">
                          <div className="truncate" title={r.service}>
                            {r.service}
                          </div>
                          {r.resource_id && (
                            <div className="truncate font-mono text-xs text-muted-foreground" title={r.resource_id}>
                              {r.resource_id}
                            </div>
                          )}
                        </td>
                        <td className="max-w-40 text-xs text-muted-foreground">
                          <div className="truncate">{r.account_name || r.account_id || "—"}</div>
                          <div className="truncate">{r.region || "—"}</div>
                        </td>
                        <td>
                          <Badge>{r.charge_type}</Badge>
                        </td>
                        <td className="text-right" title={`cost ${r.cost} + discount ${r.discount} + tax ${r.tax} = ${r.net} ${r.currency}`}>
                          <Money value={r.net} currency={currency} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
                <div className="px-2">
                  <Pagination total={records.data.total} limit={25} offset={offset} onChange={setOffset} />
                </div>
              </>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}

export default function Explorer() {
  useDocumentTitle("Cost explorer");
  return (
    <>
      <PageHeader title="Cost explorer" description="Filter, group and drill into individual billing records." actions={<CurrencyPicker />} />
      <MultiCurrencyNote />
      <NeedsData>{(currency) => <ExplorerBody currency={currency} />}</NeedsData>
    </>
  );
}
