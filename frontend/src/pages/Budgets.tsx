import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Calculator, Check, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { useSearchParams } from "react-router";
import { toast } from "sonner";
import { ErrorState, Money, Pagination, SeverityBadge, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Badge, Card, EmptyState, Field, Input, PageHeader, Progress, Select } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { money, PROVIDER_LABEL } from "@/lib/format";
import { qs, useDocumentTitle } from "@/lib/hooks";
import type { Budget, CostAlert, CurrencyInfo } from "@/lib/types";
import { formatDate } from "@/lib/utils";

interface BudgetForm {
  name: string;
  scope_type: Budget["scope_type"];
  scope_value: string;
  currency: string;
  amount: string;
  thresholds: string;
  alert_on_forecast: boolean;
}

function BudgetDialog({ budget, open, onOpenChange }: { budget: Budget | null; open: boolean; onOpenChange: (o: boolean) => void }) {
  const { id, path } = useWorkspace();
  const qc = useQueryClient();
  const currencies = useQuery({ queryKey: ["currencies", id], queryFn: () => api<CurrencyInfo[]>(path("/costs/currencies")) });
  const options = useQuery({ queryKey: ["cost-options", id], queryFn: () => api<Record<string, string[]>>(path("/costs/options")) });
  const [form, setForm] = useState<BudgetForm>(() =>
    budget
      ? { ...budget, thresholds: budget.thresholds.join(", ") }
      : { name: "", scope_type: "total", scope_value: "", currency: "", amount: "", thresholds: "50, 80, 100", alert_on_forecast: true },
  );
  const currency = form.currency || currencies.data?.[0]?.currency || "GBP";
  const save = useMutation({
    mutationFn: () => {
      const body = {
        ...form,
        currency,
        thresholds: form.thresholds
          .split(/[,\s]+/)
          .filter(Boolean)
          .map(Number),
      };
      return budget ? api(path(`/budgets/${budget.id}`), { method: "PUT", body }) : api(path("/budgets"), { body });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["budgets", id] });
      qc.invalidateQueries({ queryKey: ["alerts", id] });
      qc.invalidateQueries({ queryKey: ["overview", id] });
      toast.success(budget ? "Budget saved" : "Budget created");
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const set = <K extends keyof BudgetForm>(k: K, v: BudgetForm[K]) => setForm((f) => ({ ...f, [k]: v }));
  const scopeList = form.scope_type === "provider" ? ["aws", "azure", "gcp"] : form.scope_type === "service" ? options.data?.service : options.data?.account;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title={budget ? "Edit budget" : "New monthly budget"} description="Budgets are monthly and in one currency. Costs in other currencies are never converted into it.">
        <form
          className="space-y-4"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label="Name" htmlFor="b-name">
            <Input id="b-name" value={form.name} onChange={(e) => set("name", e.target.value)} required maxLength={120} />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Applies to" htmlFor="b-scope">
              <Select id="b-scope" value={form.scope_type} onChange={(e) => setForm((f) => ({ ...f, scope_type: e.target.value as Budget["scope_type"], scope_value: "" }))}>
                <option value="total">All costs</option>
                <option value="provider">One provider</option>
                <option value="service">One service</option>
                <option value="account">One account</option>
              </Select>
            </Field>
            {form.scope_type !== "total" && (
              <Field label={form.scope_type === "provider" ? "Provider" : form.scope_type === "service" ? "Service" : "Account ID"} htmlFor="b-scope-value">
                <Input id="b-scope-value" list="b-scope-list" value={form.scope_value} onChange={(e) => set("scope_value", e.target.value)} required maxLength={200} />
                <datalist id="b-scope-list">
                  {(scopeList ?? []).map((v) => (
                    <option key={v} value={v}>
                      {PROVIDER_LABEL[v] ?? v}
                    </option>
                  ))}
                </datalist>
              </Field>
            )}
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Monthly amount" htmlFor="b-amount">
              <Input id="b-amount" inputMode="decimal" value={form.amount} onChange={(e) => set("amount", e.target.value)} required pattern="\d+(\.\d{1,4})?" />
            </Field>
            <Field label="Currency" htmlFor="b-currency">
              <Select id="b-currency" value={currency} onChange={(e) => set("currency", e.target.value)}>
                {(currencies.data ?? [{ currency }]).map((c) => (
                  <option key={c.currency}>{c.currency}</option>
                ))}
              </Select>
            </Field>
          </div>
          <Field label="Alert thresholds (% of the budget)" htmlFor="b-thresholds" hint="Comma-separated, for example 50, 80, 100.">
            <Input id="b-thresholds" value={form.thresholds} onChange={(e) => set("thresholds", e.target.value)} />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4" checked={form.alert_on_forecast} onChange={(e) => set("alert_on_forecast", e.target.checked)} />
            Also alert when the month is projected to exceed the budget
          </label>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending}>
              {budget ? "Save budget" : "Create budget"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function BudgetCard({ b, canEdit, onEdit, onDelete }: { b: Budget; canEdit: boolean; onEdit: () => void; onDelete: () => void }) {
  const s = b.status;
  const tone = s.consumed_pct >= 100 ? "red" : s.consumed_pct >= 80 || s.projected_overspend ? "amber" : "indigo";
  return (
    <Card className="p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate font-semibold">{b.name}</h3>
          <p className="text-xs text-muted-foreground">
            {b.scope_type === "total" ? "All costs" : `${b.scope_type}: ${PROVIDER_LABEL[b.scope_value] ?? b.scope_value}`} · {s.month}
          </p>
        </div>
        {canEdit && (
          <div className="flex gap-1">
            <Button variant="ghost" size="icon" onClick={onEdit} aria-label={`Edit ${b.name}`}>
              <Pencil />
            </Button>
            <Button variant="ghost" size="icon" onClick={onDelete} aria-label={`Delete ${b.name}`}>
              <Trash2 />
            </Button>
          </div>
        )}
      </div>
      <div className="mt-4 flex items-baseline justify-between">
        <span className="text-2xl font-semibold tabular-nums">
          <Money value={s.actual} currency={b.currency} />
        </span>
        <span className="text-sm text-muted-foreground">of {money(b.amount, b.currency)}</span>
      </div>
      <div className="mt-2">
        <Progress value={s.consumed_pct / 100} tone={tone} label={`${b.name}: ${s.consumed_pct} % used`} />
      </div>
      <div className="mt-2 flex flex-wrap gap-1 text-xs">
        <Badge>{s.consumed_pct} % used</Badge>
        {s.projected && <Badge tone={s.projected_overspend ? "red" : "neutral"}>projected {money(s.projected, b.currency)}</Badge>}
        {s.projected_overspend && <Badge tone="red">over by {money(s.projected_overspend, b.currency)}</Badge>}
        {s.thresholds_crossed.map((t) => (
          <Badge key={t} tone="amber">
            {t} % crossed
          </Badge>
        ))}
      </div>
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer text-muted-foreground">How this is calculated</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-muted-foreground">
          {s.explanation.map((l) => (
            <li key={l}>{l}</li>
          ))}
          {s.projected && <li>The projection is an estimate, not a bill.</li>}
        </ul>
      </details>
    </Card>
  );
}

function BudgetsTab() {
  const { id, path, can } = useWorkspace();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Budget | null | "new">(null);
  const [deleting, setDeleting] = useState<Budget | null>(null);
  const q = useQuery({ queryKey: ["budgets", id], queryFn: () => api<Budget[]>(path("/budgets")) });
  const remove = useMutation({
    mutationFn: (b: Budget) => api(path(`/budgets/${b.id}`), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["budgets", id] });
      setDeleting(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} />;
  return (
    <>
      {can("member") && (
        <div className="mb-4 flex justify-end">
          <Button onClick={() => setEditing("new")}>
            <Plus /> New budget
          </Button>
        </div>
      )}
      {q.data!.length === 0 ? (
        <EmptyState icon={<Calculator />} title="No budgets yet" description="Set a monthly amount for all costs, a provider, a service or an account, with alert thresholds." />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {q.data!.map((b) => (
            <BudgetCard key={b.id} b={b} canEdit={can("member")} onEdit={() => setEditing(b)} onDelete={() => setDeleting(b)} />
          ))}
        </div>
      )}
      {editing && <BudgetDialog key={editing === "new" ? "new" : editing.id} budget={editing === "new" ? null : editing} open onOpenChange={(o) => !o && setEditing(null)} />}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete “${deleting?.name}”?`}
        description="The budget and its alerts are deleted. Billing data is not affected."
        onConfirm={() => deleting && remove.mutate(deleting)}
        loading={remove.isPending}
      />
    </>
  );
}

function AlertsTab() {
  const { id, path, can } = useWorkspace();
  const qc = useQueryClient();
  const [status, setStatus] = useState("open");
  const [offset, setOffset] = useState(0);
  const q = useQuery({
    queryKey: ["alerts", id, status, offset],
    queryFn: () => api<{ total: number; open: number; items: CostAlert[] }>(path(`/alerts${qs({ status, limit: 25, offset })}`)),
  });
  const ack = useMutation({
    mutationFn: (a: CostAlert) => api(path(`/alerts/${a.id}/acknowledge`), { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["alerts", id] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const evaluate = useMutation({
    mutationFn: () => api<{ created: number }>(path("/alerts/evaluate"), { method: "POST" }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["alerts", id] });
      toast.success(r.created ? `${r.created} new alert(s)` : "No new alerts");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <Select value={status} onChange={(e) => (setStatus(e.target.value), setOffset(0))} className="w-auto" aria-label="Alert status">
          <option value="open">Open</option>
          <option value="acknowledged">Acknowledged</option>
          <option value="">All</option>
        </Select>
        {can("member") && (
          <Button variant="outline" onClick={() => evaluate.mutate()} loading={evaluate.isPending}>
            <RefreshCw /> Check now
          </Button>
        )}
      </div>
      <p className="mb-4 text-xs text-muted-foreground">Alerts are checked after every import and sync and when budgets change. They appear here only; no e-mails are sent.</p>
      {q.isLoading ? (
        <Spinner />
      ) : q.error ? (
        <ErrorState error={q.error} />
      ) : q.data!.items.length === 0 ? (
        <EmptyState icon={<Bell />} title="No alerts" description="Budget thresholds, projected overspend and unusual spend will appear here." />
      ) : (
        <div className="space-y-3">
          {q.data!.items.map((a) => (
            <Card key={a.id} className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <SeverityBadge severity={a.severity} />
                    <Badge>{a.kind.replace("_", " ")}</Badge>
                    {a.status === "acknowledged" && <Badge tone="green">acknowledged</Badge>}
                  </div>
                  <h3 className="mt-2 font-medium">{a.title}</h3>
                  <p className="text-xs text-muted-foreground">{formatDate(a.created_at)}</p>
                </div>
                {a.status === "open" && can("member") && (
                  <Button variant="outline" size="sm" onClick={() => ack.mutate(a)}>
                    <Check /> Acknowledge
                  </Button>
                )}
              </div>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                {a.explanation.split("\n").map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
            </Card>
          ))}
          <Pagination total={q.data!.total} limit={25} offset={offset} onChange={setOffset} />
        </div>
      )}
    </>
  );
}

export default function Budgets() {
  useDocumentTitle("Budgets & alerts");
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "budgets";
  return (
    <>
      <PageHeader title="Budgets & alerts" description="Monthly budgets with thresholds and projected overspend. Every alert shows the data and calculation behind it." />
      <Tabs value={tab} onValueChange={(t) => setParams({ tab: t }, { replace: true })}>
        <TabsList>
          <TabsTrigger value="budgets">Budgets</TabsTrigger>
          <TabsTrigger value="alerts">Alerts</TabsTrigger>
        </TabsList>
        <TabsContent value="budgets">
          <BudgetsTab />
        </TabsContent>
        <TabsContent value="alerts">
          <AlertsTab />
        </TabsContent>
      </Tabs>
    </>
  );
}
