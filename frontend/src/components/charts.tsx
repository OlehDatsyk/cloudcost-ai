/**
 * Charts (Recharts). Rules: one y-axis, categorical colours in a fixed order by series name (never by rank,
 * more than eight series fold into "Other"), thin marks, a tooltip on hover, a legend for two or more series and a
 * table view for every chart (some palette colours are below 3:1 contrast, so values must be readable as text).
 */

import { Table2, ChartColumn } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Area, Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Button } from "@/components/ui/button";
import { money, monthLabel, shortDate, seriesColor } from "@/lib/format";
import type { ForecastPoint, TimeSeries } from "@/lib/types";
import { Table } from "./common";

const AXIS = { stroke: "var(--muted-foreground)", fontSize: 11, tickLine: false, axisLine: false } as const;

function TooltipBox({ title, rows }: { title: string; rows: { name: string; value: string; color?: string }[] }) {
  return (
    <div className="rounded-lg border border-border bg-card px-3 py-2 text-xs shadow-lg">
      <p className="mb-1 font-medium text-foreground">{title}</p>
      {rows.map((r) => (
        <div key={r.name} className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-muted-foreground">
            {r.color && <span className="inline-block size-2 rounded-sm" style={{ background: r.color }} />}
            {r.name}
          </span>
          <span className="tabular-nums text-foreground">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

/** A chart with a "Table" toggle. */
export function ChartFrame({ chart, table, height = 260, label }: { chart: ReactNode; table: ReactNode; height?: number; label: string }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <div>
      <div className="mb-1 flex justify-end">
        <Button variant="ghost" size="sm" onClick={() => setAsTable(!asTable)} aria-pressed={asTable}>
          {asTable ? <ChartColumn /> : <Table2 />} {asTable ? "Chart" : "Table"}
        </Button>
      </div>
      {asTable ? (
        <div className="max-h-80 overflow-y-auto">{table}</div>
      ) : (
        <div style={{ height }} role="img" aria-label={label}>
          {chart}
        </div>
      )}
    </div>
  );
}

function periodLabel(period: string, granularity: "day" | "month") {
  return granularity === "month" ? monthLabel(period) : shortDate(period);
}

/** Daily or monthly cost, stacked by series when the data is grouped. */
export function CostTrendChart({ data, currency, height = 260 }: { data: TimeSeries; currency: string; height?: number }) {
  // Colours follow the series name (alphabetical slot), not its rank, so filters never repaint a series.
  const order = data.series.filter((s) => s !== "Other").sort((a, b) => a.localeCompare(b));
  const rows = data.points.map((p) => {
    const row: Record<string, string | number> = { period: p.period };
    for (const s of data.series) row[s] = Number(p[s] ?? 0);
    return row;
  });
  const single = data.series.length === 1;
  const chart = (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 8 }} barCategoryGap={data.granularity === "day" ? 1 : "20%"}>
        <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
        <XAxis dataKey="period" {...AXIS} tickFormatter={(v: string) => periodLabel(v, data.granularity)} minTickGap={24} />
        <YAxis {...AXIS} width={64} tickFormatter={(v: number) => money(v, currency, { compact: true })} />
        <Tooltip
          cursor={{ fill: "var(--muted)", opacity: 0.5 }}
          content={({ active, payload, label }) =>
            active && payload?.length ? (
              <TooltipBox
                title={periodLabel(String(label), data.granularity)}
                rows={[
                  ...[...payload].reverse().map((p) => ({ name: String(p.name), value: money(Number(p.value), currency), color: String(p.color) })),
                  ...(payload.length > 1 ? [{ name: "Total", value: money(payload.reduce((a, p) => a + Number(p.value), 0), currency) }] : []),
                ]}
              />
            ) : null
          }
        />
        {!single && <Legend iconType="square" iconSize={8} wrapperStyle={{ fontSize: 12, color: "var(--foreground)" }} />}
        {data.series.map((s, i) => (
          <Bar
            key={s}
            dataKey={s}
            name={s}
            stackId="cost"
            fill={single ? "var(--series-1)" : seriesColor(s, order)}
            stroke="var(--card)"
            strokeWidth={data.granularity === "day" ? 0 : 1}
            radius={i === data.series.length - 1 ? [3, 3, 0, 0] : 0}
            isAnimationActive={false}
          />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
  const table = (
    <Table>
      <thead>
        <tr>
          <th>{data.granularity === "month" ? "Month" : "Day"}</th>
          {data.series.map((s) => (
            <th key={s} className="!text-right">
              {s}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {data.points.map((p) => (
          <tr key={p.period}>
            <td>{periodLabel(p.period, data.granularity)}</td>
            {data.series.map((s) => (
              <td key={s} className="text-right tabular-nums" title={p[s] ? `${p[s]} ${currency}` : undefined}>
                {p[s] ? money(p[s], currency) : "—"}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </Table>
  );
  return <ChartFrame chart={chart} table={table} height={height} label={`${data.granularity === "month" ? "Monthly" : "Daily"} cost in ${currency}`} />;
}

/** Actual daily cost, the forecast and its 80 % interval. */
export function ForecastChart({ points, currency, height = 300 }: { points: ForecastPoint[]; currency: string; height?: number }) {
  const rows = points.map((p) => ({ ...p, band: p.lower !== null && p.upper !== null ? [p.lower, p.upper] : null }));
  const chart = (
    <ResponsiveContainer width="100%" height="100%">
      <ComposedChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
        <CartesianGrid vertical={false} stroke="var(--chart-grid)" />
        <XAxis dataKey="date" {...AXIS} tickFormatter={(v: string) => shortDate(v)} minTickGap={28} />
        <YAxis {...AXIS} width={64} tickFormatter={(v: number) => money(v, currency, { compact: true })} />
        <Tooltip
          content={({ active, payload, label }) => {
            if (!active || !payload?.length) return null;
            const p = payload[0].payload as ForecastPoint;
            const rowsOut =
              p.actual !== null
                ? [{ name: "Actual", value: money(p.actual, currency), color: "var(--series-1)" }]
                : [
                    { name: "Forecast", value: money(p.forecast, currency), color: "var(--series-2)" },
                    { name: "80 % range", value: `${money(p.lower, currency)} – ${money(p.upper, currency)}` },
                  ];
            return <TooltipBox title={shortDate(String(label))} rows={rowsOut} />;
          }}
        />
        <Legend iconType="plainline" iconSize={12} wrapperStyle={{ fontSize: 12, color: "var(--foreground)" }} />
        <Area dataKey="band" name="80 % range" stroke="none" fill="var(--series-2)" fillOpacity={0.15} isAnimationActive={false} connectNulls={false} legendType="square" />
        <Line dataKey="actual" name="Actual" stroke="var(--series-1)" strokeWidth={2} dot={false} isAnimationActive={false} connectNulls={false} />
        <Line dataKey="forecast" name="Forecast" stroke="var(--series-2)" strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  );
  const table = (
    <Table>
      <thead>
        <tr>
          <th>Day</th>
          <th className="!text-right">Actual</th>
          <th className="!text-right">Forecast</th>
          <th className="!text-right">80 % range</th>
        </tr>
      </thead>
      <tbody>
        {points.map((p) => (
          <tr key={p.date}>
            <td>{shortDate(p.date)}</td>
            <td className="text-right tabular-nums">{p.actual !== null ? money(p.actual, currency) : "—"}</td>
            <td className="text-right tabular-nums">{p.forecast !== null ? money(p.forecast, currency) : "—"}</td>
            <td className="text-right tabular-nums">{p.lower !== null ? `${money(p.lower, currency)} – ${money(p.upper, currency)}` : "—"}</td>
          </tr>
        ))}
      </tbody>
    </Table>
  );
  return <ChartFrame chart={chart} table={table} height={height} label={`Daily cost and forecast in ${currency}`} />;
}

/** A horizontal share bar for breakdown tables (the number is always printed next to it). */
export function ShareBar({ value }: { value: number | null }) {
  const pct = Math.max(0, Math.min(100, value ?? 0));
  return (
    <div className="h-1.5 w-full min-w-16 overflow-hidden rounded-full bg-muted" aria-hidden>
      <div className="h-full rounded-full bg-[color:var(--series-1)]" style={{ width: `${pct}%` }} />
    </div>
  );
}
