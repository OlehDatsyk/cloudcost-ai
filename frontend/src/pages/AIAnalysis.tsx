import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Download, ShieldAlert, Sparkles, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { CurrencyPicker, ErrorState, Money, SourceLabel, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, Field, Input, PageHeader, Select } from "@/components/ui/primitives";
import { api, downloadFile, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useCurrency, useDocumentTitle } from "@/lib/hooks";
import type { AIStatus, Analysis, Cited, EvidenceItem, Paged } from "@/lib/types";
import { cn, formatDate } from "@/lib/utils";

const TASKS = [
  { value: "summary", label: "Summarise spend", hint: "What the bill consists of and what stands out." },
  { value: "explain_change", label: "Explain cost changes", hint: "Why spend went up or down compared with the previous period." },
  { value: "recommendations", label: "Optimisation ideas", hint: "Possible inefficiencies, each tied to billing evidence. Nothing is changed automatically." },
  { value: "management_report", label: "Management report", hint: "A short report for non-technical readers." },
  { value: "glossary", label: "Explain a billing term", hint: "For example: Savings Plan, egress, amortised cost, FOCUS." },
] as const;

function Evidence({ ids, items }: { ids: string[]; items: EvidenceItem[] }) {
  return (
    <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">
      {ids.map((id) => {
        const item = items.find((e) => e.id === id);
        const detail = item
          ? Object.entries(item)
              .filter(([k]) => k !== "id")
              .map(([k, v]) => `${k}: ${String(v)}`)
              .join("\n")
          : "";
        return (
          <Badge key={id} tone="neutral" className="cursor-help font-mono" title={detail}>
            {id}
          </Badge>
        );
      })}
    </span>
  );
}

function CitedList({ title, points, items }: { title: string; points: Cited[]; items: EvidenceItem[] }) {
  if (!points.length) return null;
  return (
    <div>
      <h3 className="mb-2 text-sm font-semibold">{title}</h3>
      <ul className="list-disc space-y-1.5 pl-5 text-sm">
        {points.map((p, i) => (
          <li key={i}>
            {p.text}
            <Evidence ids={p.evidence} items={items} />
          </li>
        ))}
      </ul>
    </div>
  );
}

function AnalysisView({ a }: { a: Analysis }) {
  const { path, can } = useWorkspace();
  const o = a.output ?? {};
  const ev = a.evidence?.items ?? [];
  const v = a.validation;
  const cur = a.params.currency ?? "";
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-2">
        <div>
          <CardTitle className="text-base">{a.title}</CardTitle>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <SourceLabel source={a.source} provider={a.provider} />
            {formatDate(a.created_at)}
            {cur && ` · ${cur} · last ${a.params.days} days of data`}
          </p>
        </div>
        {can("member") && (
          <Button variant="outline" size="sm" onClick={() => downloadFile(path(`/reports/analyses/${a.id}.md`), "analysis.md").catch((e) => toast.error(errorMessage(e)))}>
            <Download /> Markdown
          </Button>
        )}
      </CardHeader>
      <CardContent className="space-y-5">
        {v?.note && <Alert tone={v.ai_failed ? "warning" : "info"}>{v.note}</Alert>}
        {(o.headline || o.title || o.term) && <h2 className="text-lg font-semibold">{o.headline ?? o.title ?? o.term}</h2>}
        {(o.summary || o.executive_summary || o.explanation) && <p className="text-sm leading-relaxed">{o.summary ?? o.executive_summary ?? o.explanation}</p>}
        <CitedList title="Key points" points={o.key_points ?? []} items={ev} />
        <CitedList title="Drivers" points={o.drivers ?? []} items={ev} />
        {(o.sections ?? []).map((s) => (
          <div key={s.heading}>
            <h3 className="text-sm font-semibold">{s.heading}</h3>
            <p className="mt-1 text-sm">
              {s.body}
              <Evidence ids={s.evidence} items={ev} />
            </p>
          </div>
        ))}
        {(o.items ?? []).length > 0 && (
          <div className="space-y-3">
            <Alert tone="info">Suggestions only. CloudCost never stops, deletes, resizes or changes cloud resources: review each one with the resource owner first.</Alert>
            {o.items!.map((r) => (
              <div key={r.title} className="rounded-lg border border-border p-4">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-medium">{r.title}</h3>
                  <Badge>{r.category.replace("_", " ")}</Badge>
                  <Badge tone={r.confidence === "high" ? "green" : r.confidence === "medium" ? "amber" : "neutral"}>{r.confidence} confidence</Badge>
                </div>
                <p className="mt-2 text-sm">
                  <span className="text-muted-foreground">Finding: </span>
                  {r.finding}
                  <Evidence ids={r.evidence} items={ev} />
                </p>
                <p className="mt-1 text-sm">
                  <span className="text-muted-foreground">Suggestion: </span>
                  {r.suggestion}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {r.estimated_monthly_savings ? (
                    <>
                      Possible saving up to <Money value={r.estimated_monthly_savings} currency={r.savings_currency ?? cur} />
                      /month — {r.savings_basis || "estimate"} (checked: not more than the cited monthly cost).
                    </>
                  ) : (
                    "No savings estimate: the billing data alone does not support one."
                  )}
                </p>
              </div>
            ))}
          </div>
        )}
        {o.notes && <p className="text-sm text-muted-foreground">{o.notes}</p>}
        {[
          ["Caveats", o.caveats],
          ["Risks", o.risks],
          ["Next steps", o.next_steps],
          ["Related terms", o.related_terms],
        ].map(([label, list]) =>
          (list as string[] | undefined)?.length ? (
            <div key={label as string}>
              <h3 className="mb-1 text-sm font-semibold">{label as string}</h3>
              <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                {(list as string[]).map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </div>
          ) : null,
        )}
        {v && (v.dropped.length > 0 || v.savings_removed.length > 0 || (v.flagged_texts ?? 0) > 0) && (
          <details className="rounded-lg border border-warning/30 bg-warning/5 p-3 text-sm">
            <summary className="flex cursor-pointer items-center gap-2 font-medium text-warning">
              <ShieldAlert className="size-4" /> Validation removed {v.dropped.length + v.savings_removed.length} item(s)
              {(v.flagged_texts ?? 0) > 0 && ` · ${v.flagged_texts} instruction-like text(s) in the billing data were neutralised`}
            </summary>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-muted-foreground">
              {v.dropped.map((d, i) => (
                <li key={`d${i}`}>
                  “{d.text}” — {d.reason}
                </li>
              ))}
              {v.savings_removed.map((d, i) => (
                <li key={`s${i}`}>
                  Savings removed from “{d.text}” — {d.reason}
                </li>
              ))}
            </ul>
          </details>
        )}
        {ev.length > 0 && (
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">Billing evidence used ({ev.length} items)</summary>
            <ul className="mt-2 space-y-1 font-mono text-xs text-muted-foreground">
              {ev.map((e) => (
                <li key={e.id}>
                  <span className="text-foreground">{e.id}</span>{" "}
                  {Object.entries(e)
                    .filter(([k]) => k !== "id")
                    .map(([k, val]) => `${k}=${String(val)}`)
                    .join(" · ")}
                </li>
              ))}
            </ul>
          </details>
        )}
      </CardContent>
    </Card>
  );
}

export default function AIAnalysis() {
  useDocumentTitle("AI analysis");
  const { id, path, can } = useWorkspace();
  const qc = useQueryClient();
  const { currency } = useCurrency();
  const [task, setTask] = useState<(typeof TASKS)[number]["value"]>("summary");
  const [days, setDays] = useState("30");
  const [focus, setFocus] = useState("");
  const [useAi, setUseAi] = useState(true);
  const [selected, setSelected] = useState<string | null>(null);
  const status = useQuery({ queryKey: ["ai-status", id], queryFn: () => api<AIStatus>(path("/ai/status")) });
  const list = useQuery({ queryKey: ["analyses", id], queryFn: () => api<Paged<Analysis>>(path("/ai/analyses?limit=50")) });
  const current = useQuery({
    queryKey: ["analysis", id, selected],
    queryFn: () => api<Analysis>(path(`/ai/analyses/${selected}`)),
    enabled: !!selected,
  });
  const run = useMutation({
    mutationFn: () => api<Analysis>(path("/ai/analyses"), { body: { task, currency, days: Number(days), focus: focus || null, use_ai: useAi } }),
    onSuccess: (a) => {
      qc.setQueryData(["analysis", id, a.id], a);
      qc.invalidateQueries({ queryKey: ["analyses", id] });
      qc.invalidateQueries({ queryKey: ["ai-status", id] });
      setSelected(a.id);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (aid: string) => api(path(`/ai/analyses/${aid}`), { method: "DELETE" }),
    onSuccess: () => {
      setSelected(null);
      qc.invalidateQueries({ queryKey: ["analyses", id] });
    },
  });
  const s = status.data;
  const aiPossible = !!s?.configured && !!s?.workspace_enabled;
  const taskInfo = TASKS.find((t) => t.value === task)!;
  return (
    <>
      <PageHeader
        title="AI analysis"
        description="Summaries, explanations, optimisation ideas and reports that must cite your billing evidence. Without AI, the same analyses are computed by rules."
        actions={<CurrencyPicker />}
      />
      <div className="grid gap-6 xl:grid-cols-3">
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">New analysis</CardTitle>
            </CardHeader>
            <CardContent>
              <form
                className="space-y-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  run.mutate();
                }}
              >
                <Field label="Analysis" htmlFor="ai-task" hint={taskInfo.hint}>
                  <Select id="ai-task" value={task} onChange={(e) => setTask(e.target.value as typeof task)}>
                    {TASKS.map((t) => (
                      <option key={t.value} value={t.value}>
                        {t.label}
                      </option>
                    ))}
                  </Select>
                </Field>
                {task !== "glossary" && (
                  <Field label="Period" htmlFor="ai-days">
                    <Select id="ai-days" value={days} onChange={(e) => setDays(e.target.value)}>
                      <option value="7">Last 7 days of data</option>
                      <option value="30">Last 30 days of data</option>
                      <option value="90">Last 90 days of data</option>
                    </Select>
                  </Field>
                )}
                <Field label={task === "glossary" ? "Term" : "Focus (optional)"} htmlFor="ai-focus" hint={task === "glossary" ? undefined : "A service name to concentrate on."}>
                  <Input id="ai-focus" value={focus} onChange={(e) => setFocus(e.target.value)} maxLength={200} required={task === "glossary"} />
                </Field>
                <label className={cn("flex items-center gap-2 text-sm", !aiPossible && "text-muted-foreground")}>
                  <input type="checkbox" className="size-4" checked={useAi && aiPossible} disabled={!aiPossible} onChange={(e) => setUseAi(e.target.checked)} />
                  Use AI ({s?.configured ? `${s.provider}, ${s.requests_today}/${s.requests_per_day} today` : "not configured"})
                </label>
                {s && !s.workspace_enabled && <p className="text-xs text-muted-foreground">AI is switched off for this workspace (Settings).</p>}
                {s && !s.configured && <p className="text-xs text-muted-foreground">{s.message} Rule-based analysis is used instead.</p>}
                <Button type="submit" className="w-full" loading={run.isPending} disabled={!can("member") || (task !== "glossary" && !currency)}>
                  <Sparkles /> Run analysis
                </Button>
                {!can("member") && <p className="text-xs text-muted-foreground">Viewers can read analyses but not run them.</p>}
              </form>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">Previous analyses</CardTitle>
            </CardHeader>
            <CardContent className="px-2 pt-0">
              {list.data?.items.length === 0 && <p className="px-3 text-sm text-muted-foreground">None yet.</p>}
              <ul className="space-y-0.5">
                {list.data?.items.map((a) => (
                  <li key={a.id} className="flex items-center gap-1">
                    <button
                      className={cn("min-w-0 flex-1 rounded-md px-3 py-2 text-left text-sm hover:bg-muted", selected === a.id && "bg-accent/10")}
                      onClick={() => setSelected(a.id)}
                    >
                      <span className="block truncate font-medium">{a.title}</span>
                      <span className="text-xs text-muted-foreground">
                        {a.source === "ai" ? "AI" : "Rules"} · {formatDate(a.created_at)}
                      </span>
                    </button>
                    {can("member") && (
                      <Button variant="ghost" size="icon" onClick={() => remove.mutate(a.id)} aria-label={`Delete ${a.title}`}>
                        <Trash2 />
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </CardContent>
          </Card>
        </div>
        <div className="xl:col-span-2">
          {run.isPending ? (
            <Spinner label="Analysing" />
          ) : !selected ? (
            <EmptyState icon={<Bot />} title="Run an analysis" description="Results show where each statement comes from. Statements that cite no billing evidence are removed automatically." />
          ) : current.isLoading ? (
            <Spinner />
          ) : current.error ? (
            <ErrorState error={current.error} />
          ) : (
            current.data && <AnalysisView a={current.data} />
          )}
        </div>
      </div>
    </>
  );
}
