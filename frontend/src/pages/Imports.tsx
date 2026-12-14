import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileUp, Trash2, Upload } from "lucide-react";
import { type FormEvent, useRef, useState } from "react";
import { toast } from "sonner";
import { ErrorState, ImportStatusBadge, Money, Pagination, Spinner, Table } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, Field, Input, PageHeader, Select } from "@/components/ui/primitives";
import { ApiError, api, downloadFile, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { bytes, PROVIDER_LABEL } from "@/lib/format";
import { useDocumentTitle, useMeta } from "@/lib/hooks";
import type { BillingImport, CloudAccount, Paged } from "@/lib/types";
import { formatDate } from "@/lib/utils";

const TIMEZONES = ["UTC", "Europe/London", "Europe/Berlin", "America/New_York", "America/Los_Angeles", "Asia/Tokyo", "Australia/Sydney"];

function UploadCard() {
  const { id, path, can } = useWorkspace();
  const meta = useMeta();
  const qc = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState("auto");
  const [currency, setCurrency] = useState("");
  const [timezone, setTimezone] = useState("UTC");
  const [dateFormat, setDateFormat] = useState("auto");
  const [overlap, setOverlap] = useState("skip_duplicates");
  const [account, setAccount] = useState("");
  const accounts = useQuery({ queryKey: ["accounts", id], queryFn: () => api<CloudAccount[]>(path("/cloud-accounts")) });
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("format", format);
      form.append("default_currency", currency);
      form.append("timezone", timezone);
      form.append("date_format", dateFormat);
      form.append("on_overlap", overlap);
      form.append("cloud_account_id", account);
      return api<BillingImport>(path("/imports"), { form });
    },
    onSuccess: (imp) => {
      qc.invalidateQueries({ queryKey: ["imports", id] });
      qc.invalidateQueries({ queryKey: ["currencies", id] });
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
      if (imp.status === "failed") toast.error(`Import failed: ${imp.error_message}`);
      else toast.success(imp.status === "pending" || imp.status === "processing" ? "Upload received: processing" : `Imported ${imp.rows_imported.toLocaleString()} records`);
    },
    onError: (e) => toast.error(e instanceof ApiError && e.status === 409 ? errorMessage(e) : `Upload failed: ${errorMessage(e)}`),
  });
  if (!can("member")) return null;
  const maxMb = Math.round((meta.data?.limits.max_import_bytes ?? 0) / 1024 ** 2);
  return (
    <Card className="mb-6">
      <CardHeader>
        <CardTitle className="text-base">Import a billing file</CardTitle>
        <p className="text-sm text-muted-foreground">
          CSV or gzip-compressed CSV, up to {maxMb || "—"} MB. The format is detected from the columns. The original file is kept so the import can be audited.{" "}
          <button className="text-accent underline" onClick={() => downloadFile(path("/imports/template.csv"), "cloudcost_template.csv").catch((e) => toast.error(errorMessage(e)))}>
            Download the CloudCost template
          </button>
          .
        </p>
      </CardHeader>
      <CardContent>
        <form
          className="space-y-4"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            if (file) upload.mutate();
          }}
        >
          <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-input px-4 py-6 text-sm text-muted-foreground hover:bg-muted/50">
            <FileUp className="size-6 text-accent" />
            {file ? (
              <span className="text-foreground">
                {file.name} · {bytes(file.size)}
              </span>
            ) : (
              "Choose a .csv or .csv.gz file"
            )}
            <input ref={fileRef} type="file" accept=".csv,.gz,.txt,text/csv" className="sr-only" onChange={(e) => setFile(e.target.files?.[0] ?? null)} aria-label="Billing file" />
          </label>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Field label="Format" htmlFor="imp-format">
              <Select id="imp-format" value={format} onChange={(e) => setFormat(e.target.value)}>
                <option value="auto">Detect automatically</option>
                {(meta.data?.import_formats ?? []).map((f) => (
                  <option key={f.name} value={f.name}>
                    {f.label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Cloud account (optional)" htmlFor="imp-account">
              <Select id="imp-account" value={account} onChange={(e) => setAccount(e.target.value)}>
                <option value="">None</option>
                {(accounts.data ?? []).map((a) => (
                  <option key={a.id} value={a.id}>
                    {PROVIDER_LABEL[a.provider]} · {a.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Currency for rows without one" htmlFor="imp-currency" hint="Leave empty to reject such rows. Never assumed.">
              <Input id="imp-currency" value={currency} onChange={(e) => setCurrency(e.target.value.toUpperCase())} maxLength={3} placeholder="e.g. USD" />
            </Field>
            <Field label="Time zone of dates without one" htmlFor="imp-tz">
              <Select id="imp-tz" value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                {TIMEZONES.map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </Select>
            </Field>
            <Field label="Dates like 03/04/2026 are" htmlFor="imp-date">
              <Select id="imp-date" value={dateFormat} onChange={(e) => setDateFormat(e.target.value)}>
                <option value="auto">Ambiguous: reject (Azure files use month/day)</option>
                <option value="MDY">Month/day/year</option>
                <option value="DMY">Day/month/year</option>
              </Select>
            </Field>
            <Field label="If earlier imports cover the same dates" htmlFor="imp-overlap">
              <Select id="imp-overlap" value={overlap} onChange={(e) => setOverlap(e.target.value)}>
                <option value="skip_duplicates">Skip lines already imported</option>
                <option value="replace_period">Replace them (restated export)</option>
              </Select>
            </Field>
          </div>
          <Button type="submit" loading={upload.isPending} disabled={!file}>
            <Upload /> Import
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

function ImportDetail({ importId, onClose }: { importId: string; onClose: () => void }) {
  const { id, path, can } = useWorkspace();
  const qc = useQueryClient();
  const [deleting, setDeleting] = useState(false);
  const q = useQuery({
    queryKey: ["import", id, importId],
    queryFn: () => api<BillingImport>(path(`/imports/${importId}`)),
    refetchInterval: (query) => (["pending", "processing"].includes(query.state.data?.status ?? "") ? 2000 : false),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/imports/${importId}`), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries();
      toast.success("Import and its records deleted");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const imp = q.data;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={imp?.filename ?? "Import"} description={imp ? `${imp.source === "api" ? "Provider API sync" : "CSV upload"} · ${formatDate(imp.created_at)}` : undefined}>
        {q.isLoading ? (
          <Spinner />
        ) : q.error ? (
          <ErrorState error={q.error} />
        ) : (
          imp && (
            <div className="max-h-[70vh] space-y-4 overflow-y-auto pr-1 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <ImportStatusBadge status={imp.status} />
                {imp.detected_format && <Badge>{imp.detected_format}</Badge>}
                {imp.provider && <Badge>{PROVIDER_LABEL[imp.provider] ?? imp.provider}</Badge>}
                {imp.period_start && (
                  <span className="text-xs text-muted-foreground">
                    {imp.period_start} – {imp.period_end}
                  </span>
                )}
              </div>
              {imp.error_message && <Alert tone="error">{imp.error_message}</Alert>}
              <dl className="grid grid-cols-5 gap-2 text-center">
                {(
                  [
                    ["Rows", imp.rows_total],
                    ["Imported", imp.rows_imported],
                    ["Duplicates", imp.rows_duplicate],
                    ["Rejected", imp.rows_rejected],
                    ["Skipped", imp.rows_skipped],
                  ] as const
                ).map(([label, n]) => (
                  <div key={label} className="rounded-lg bg-muted/60 p-2">
                    <dt className="text-xs text-muted-foreground">{label}</dt>
                    <dd className="font-semibold tabular-nums">{n.toLocaleString()}</dd>
                  </div>
                ))}
              </dl>
              {Object.keys(imp.totals).length > 0 && (
                <Table>
                  <thead>
                    <tr>
                      <th>Currency</th>
                      <th className="!text-right">Cost</th>
                      <th className="!text-right">Credits</th>
                      <th className="!text-right">Tax</th>
                      <th className="!text-right">Net</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(imp.totals).map(([cur, t]) => (
                      <tr key={cur}>
                        <td>{cur}</td>
                        <td className="text-right">
                          <Money value={t.cost} currency={cur} />
                        </td>
                        <td className="text-right">
                          <Money value={t.discount} currency={cur} />
                        </td>
                        <td className="text-right">
                          <Money value={t.tax} currency={cur} />
                        </td>
                        <td className="text-right font-medium">
                          <Money value={t.net} currency={cur} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
              {imp.warnings.length > 0 && (
                <Alert tone="warning" title="Warnings">
                  <ul className="list-disc space-y-1 pl-4">
                    {imp.warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                </Alert>
              )}
              {(imp.errors ?? []).length > 0 && (
                <div>
                  <h3 className="mb-1 font-medium">Rejected rows {imp.rows_rejected > (imp.errors?.length ?? 0) && `(first ${imp.errors?.length})`}</h3>
                  <ul className="max-h-48 space-y-1 overflow-y-auto rounded-lg border border-border p-2 font-mono text-xs">
                    {imp.errors!.map((e) => (
                      <li key={e.row}>
                        Row {e.row}: {e.message}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <p className="break-all font-mono text-[11px] text-muted-foreground">{imp.sha256 && `SHA-256 ${imp.sha256}`}</p>
              <div className="flex flex-wrap justify-end gap-2">
                {imp.source === "csv" && can("member") && (
                  <Button variant="outline" size="sm" onClick={() => downloadFile(path(`/imports/${imp.id}/original`), imp.filename).catch((e) => toast.error(errorMessage(e)))}>
                    <Download /> Original file
                  </Button>
                )}
                {can("admin") && !["pending", "processing"].includes(imp.status) && (
                  <Button variant="destructive" size="sm" onClick={() => setDeleting(true)}>
                    <Trash2 /> Delete import
                  </Button>
                )}
              </div>
              <ConfirmDialog
                open={deleting}
                onOpenChange={setDeleting}
                title="Delete this import?"
                description={`Its ${imp.rows_imported.toLocaleString()} billing records and the stored file are deleted permanently. Dashboards, budgets and forecasts update immediately.`}
                onConfirm={() => remove.mutate()}
                loading={remove.isPending}
              />
            </div>
          )
        )}
      </DialogContent>
    </Dialog>
  );
}

export default function Imports() {
  useDocumentTitle("Billing imports");
  const { id, path } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["imports", id, offset],
    queryFn: () => api<Paged<BillingImport>>(path(`/imports?limit=25&offset=${offset}`)),
    refetchInterval: (query) => (query.state.data?.items.some((i) => ["pending", "processing"].includes(i.status)) ? 2000 : false),
  });
  return (
    <>
      <PageHeader title="Billing imports" description="Upload billing exports and follow every import and provider sync: rows, totals, warnings and rejected lines." />
      <UploadCard />
      {q.isLoading ? (
        <Spinner />
      ) : q.error ? (
        <ErrorState error={q.error} />
      ) : q.data!.items.length === 0 ? (
        <EmptyState icon={<Upload />} title="No imports yet" description="Synthetic sample files are in the repository's samples folder if you want to try it out." />
      ) : (
        <Card>
          <Table>
            <thead>
              <tr>
                <th>File / sync</th>
                <th>Status</th>
                <th>Format</th>
                <th>Period</th>
                <th className="!text-right">Records</th>
                <th>Totals</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {q.data!.items.map((i) => (
                <tr key={i.id} className="cursor-pointer hover:bg-muted/60" onClick={() => setOpen(i.id)} tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setOpen(i.id)}>
                  <td className="max-w-64">
                    <div className="truncate font-medium" title={i.filename}>
                      {i.filename}
                    </div>
                    <div className="text-xs text-muted-foreground">{i.source === "api" ? "Provider API" : bytes(i.size_bytes)}</div>
                  </td>
                  <td>
                    <ImportStatusBadge status={i.status} />
                    {i.warnings.length > 0 && (
                      <Badge tone="amber" className="ml-1">
                        {i.warnings.length} warning{i.warnings.length > 1 ? "s" : ""}
                      </Badge>
                    )}
                  </td>
                  <td className="text-xs">{i.detected_format || "—"}</td>
                  <td className="whitespace-nowrap text-xs">{i.period_start ? `${i.period_start} – ${i.period_end}` : "—"}</td>
                  <td className="text-right tabular-nums">
                    {i.rows_imported.toLocaleString()}
                    {i.rows_rejected > 0 && <div className="text-xs text-danger">{i.rows_rejected.toLocaleString()} rejected</div>}
                    {i.rows_duplicate > 0 && <div className="text-xs text-muted-foreground">{i.rows_duplicate.toLocaleString()} duplicate</div>}
                  </td>
                  <td className="text-xs">
                    {Object.entries(i.totals).map(([cur, t]) => (
                      <div key={cur}>
                        <Money value={t.net} currency={cur} />
                      </div>
                    ))}
                  </td>
                  <td className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(i.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
          <div className="px-4 pb-3">
            <Pagination total={q.data!.total} limit={25} offset={offset} onChange={setOffset} />
          </div>
        </Card>
      )}
      {open && <ImportDetail importId={open} onClose={() => setOpen(null)} />}
    </>
  );
}
