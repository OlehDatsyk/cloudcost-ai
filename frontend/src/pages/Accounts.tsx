import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Cloud, KeyRound, Plus, RefreshCw, ShieldCheck, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";
import { ErrorState, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Badge, Card, EmptyState, Field, Input, PageHeader, Select, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { PROVIDER_LABEL } from "@/lib/format";
import { useDocumentTitle, useMeta } from "@/lib/hooks";
import type { BillingImport, CloudAccount, FieldSpec, Provider, ProviderInfo } from "@/lib/types";
import { formatDate, timeAgo } from "@/lib/utils";

const STATUS: Record<CloudAccount["status"], { tone: "green" | "red" | "amber" | "neutral"; label: string }> = {
  manual: { tone: "neutral", label: "CSV imports only" },
  not_connected: { tone: "amber", label: "Not connected" },
  connected: { tone: "green", label: "Connected (read-only)" },
  error: { tone: "red", label: "Connection error" },
};

function FieldInputs({ fields, values, onChange, prefix, secretPlaceholder }: { fields: FieldSpec[]; values: Record<string, string>; onChange: (v: Record<string, string>) => void; prefix: string; secretPlaceholder?: string }) {
  return (
    <>
      {fields.map((f) => (
        <Field key={f.name} label={`${f.label}${f.required ? "" : " (optional)"}`} htmlFor={`${prefix}-${f.name}`} hint={f.help || undefined}>
          {f.multiline ? (
            <Textarea
              id={`${prefix}-${f.name}`}
              value={values[f.name] ?? ""}
              onChange={(e) => onChange({ ...values, [f.name]: e.target.value })}
              rows={5}
              className="font-mono text-xs"
              autoComplete="off"
              spellCheck={false}
              placeholder={secretPlaceholder}
            />
          ) : (
            <Input
              id={`${prefix}-${f.name}`}
              type={f.secret ? "password" : "text"}
              value={values[f.name] ?? ""}
              onChange={(e) => onChange({ ...values, [f.name]: e.target.value })}
              autoComplete="off"
              spellCheck={false}
              placeholder={f.secret ? secretPlaceholder : undefined}
            />
          )}
        </Field>
      ))}
    </>
  );
}

function Permissions({ info }: { info: ProviderInfo }) {
  return (
    <details className="rounded-lg border border-border p-3 text-sm">
      <summary className="flex cursor-pointer items-center gap-2 font-medium">
        <ShieldCheck className="size-4 text-success" /> Read-only permissions to grant
      </summary>
      <div className="mt-2 space-y-2 text-xs text-muted-foreground">
        <p>{info.permissions.summary}</p>
        {info.permissions.role && (
          <p>
            Role: {info.permissions.role}
            {info.permissions.scope && ` on ${info.permissions.scope}`}
          </p>
        )}
        {info.permissions.roles && <p>Roles: {info.permissions.roles.join(", ")}</p>}
        {info.permissions.oauth_scope && <p>OAuth scope: {info.permissions.oauth_scope}</p>}
        {info.permissions.policy !== undefined && <pre className="overflow-x-auto rounded bg-muted p-2 font-mono text-[11px] text-foreground">{JSON.stringify(info.permissions.policy, null, 2)}</pre>}
        <p>{info.detail_note}</p>
        <p>{info.cost_note}</p>
        <p className="text-warning">{info.verification}</p>
      </div>
    </details>
  );
}

function AddAccountDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { id, path } = useWorkspace();
  const meta = useMeta();
  const qc = useQueryClient();
  const [provider, setProvider] = useState<Provider>("aws");
  const [name, setName] = useState("");
  const [externalId, setExternalId] = useState("");
  const [api_, setApi] = useState(false);
  const [settings, setSettings] = useState<Record<string, string>>({});
  const [creds, setCreds] = useState<Record<string, string>>({});
  const info = meta.data?.providers.find((p) => p.provider === provider);
  const create = useMutation({
    mutationFn: () =>
      api<CloudAccount>(path("/cloud-accounts"), {
        body: {
          provider,
          name,
          external_id: externalId,
          connection_type: api_ ? "api" : "manual",
          settings: api_ ? settings : {},
          credentials: api_ && Object.values(creds).some(Boolean) ? creds : null,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["accounts", id] });
      toast.success("Cloud account added");
      setCreds({});
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Add cloud account" description="Use it to label CSV imports, or connect it to the provider's billing API with read-only credentials.">
        <form
          className="max-h-[70vh] space-y-4 overflow-y-auto pr-1"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <div className="grid grid-cols-2 gap-3">
            <Field label="Provider" htmlFor="acc-provider">
              <Select id="acc-provider" value={provider} onChange={(e) => (setProvider(e.target.value as Provider), setSettings({}), setCreds({}))}>
                <option value="aws">AWS</option>
                <option value="azure">Azure</option>
                <option value="gcp">Google Cloud</option>
              </Select>
            </Field>
            <Field label="Name" htmlFor="acc-name">
              <Input id="acc-name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} />
            </Field>
          </div>
          <Field label="Account / subscription / billing ID (optional)" htmlFor="acc-ext">
            <Input id="acc-ext" value={externalId} onChange={(e) => setExternalId(e.target.value)} maxLength={200} />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4" checked={api_} onChange={(e) => setApi(e.target.checked)} />
            Connect to the {info?.api ?? "billing API"} (read-only)
          </label>
          {api_ && info && (
            <>
              <Permissions info={info} />
              <FieldInputs fields={info.setting_fields} values={settings} onChange={setSettings} prefix="set" />
              <FieldInputs fields={info.credential_fields} values={creds} onChange={setCreds} prefix="cred" />
              <p className="text-xs text-muted-foreground">
                Credentials are encrypted before they are stored and are never shown again or sent to the browser. You can add them later; until then the account is shown as
                not connected.
              </p>
            </>
          )}
          <div className="flex justify-end">
            <Button type="submit" loading={create.isPending} disabled={!name.trim()}>
              Add account
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CredentialsDialog({ account, onClose }: { account: CloudAccount; onClose: () => void }) {
  const { id, path } = useWorkspace();
  const meta = useMeta();
  const qc = useQueryClient();
  const info = meta.data?.providers.find((p) => p.provider === account.provider);
  const [creds, setCreds] = useState<Record<string, string>>({});
  const [settings, setSettings] = useState<Record<string, string>>(account.settings);
  const save = useMutation({
    mutationFn: async () => {
      if (JSON.stringify(settings) !== JSON.stringify(account.settings)) await api(path(`/cloud-accounts/${account.id}`), { method: "PATCH", body: { settings } });
      if (Object.values(creds).some(Boolean)) await api(path(`/cloud-accounts/${account.id}/credentials`), { method: "PUT", body: { credentials: creds } });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["accounts", id] });
      toast.success("Saved. Use “Test connection” to verify.");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!info) return null;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={`API connection · ${account.name}`} description={account.credentials_configured ? `Credentials are set (${account.credentials_hint}). Enter new values to replace them.` : "No credentials yet."}>
        <form
          className="max-h-[70vh] space-y-4 overflow-y-auto pr-1"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Permissions info={info} />
          <FieldInputs fields={info.setting_fields} values={settings} onChange={setSettings} prefix="eset" />
          <FieldInputs fields={info.credential_fields} values={creds} onChange={setCreds} prefix="ecred" secretPlaceholder={account.credentials_configured ? "•••••••• (unchanged)" : undefined} />
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SyncDialog({ account, onClose }: { account: CloudAccount; onClose: () => void }) {
  const { id, path } = useWorkspace();
  const meta = useMeta();
  const qc = useQueryClient();
  const today = new Date().toISOString().slice(0, 10);
  const monthAgo = new Date(Date.now() - 30 * 86400_000).toISOString().slice(0, 10);
  const [start, setStart] = useState(monthAgo);
  const [end, setEnd] = useState(today);
  const sync = useMutation({
    mutationFn: () => api<BillingImport>(path(`/cloud-accounts/${account.id}/sync`), { body: { start, end } }),
    onSuccess: (imp) => {
      qc.invalidateQueries({ queryKey: ["accounts", id] });
      qc.invalidateQueries({ queryKey: ["imports", id] });
      toast.success(imp.status === "completed" ? `Synced ${imp.rows_imported} records` : "Sync started: follow it under Billing imports");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const info = meta.data?.providers.find((p) => p.provider === account.provider);
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={`Sync ${account.name}`} description={`Reads daily costs from the ${info?.api ?? "provider API"} for the dates below (at most ${meta.data?.limits.max_sync_days ?? 93} days). Earlier syncs of the same dates are replaced.`}>
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            sync.mutate();
          }}
        >
          <div className="grid grid-cols-2 gap-3">
            <Field label="From" htmlFor="sync-start">
              <Input id="sync-start" type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} required />
            </Field>
            <Field label="To" htmlFor="sync-end">
              <Input id="sync-end" type="date" value={end} max={today} onChange={(e) => setEnd(e.target.value)} required />
            </Field>
          </div>
          {info && <p className="text-xs text-muted-foreground">{info.cost_note}</p>}
          <div className="flex justify-end">
            <Button type="submit" loading={sync.isPending}>
              <RefreshCw /> Sync
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function AccountCard({ a }: { a: CloudAccount }) {
  const { id, path, can } = useWorkspace();
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const verify = useMutation({
    mutationFn: () => api<{ ok: boolean; message: string }>(path(`/cloud-accounts/${a.id}/verify`), { method: "POST" }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["accounts", id] });
      if (r.ok) toast.success(r.message);
      else toast.error(r.message);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(path(`/cloud-accounts/${a.id}`), { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["accounts", id] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const s = STATUS[a.status];
  return (
    <Card className="p-5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <Badge>{PROVIDER_LABEL[a.provider]}</Badge>
            <Badge tone={s.tone}>{s.label}</Badge>
          </div>
          <h3 className="mt-2 truncate font-semibold">{a.name}</h3>
          {a.external_id && <p className="font-mono text-xs text-muted-foreground">{a.external_id}</p>}
        </div>
        {can("admin") && (
          <Button variant="ghost" size="icon" onClick={() => setDeleting(true)} aria-label={`Delete ${a.name}`}>
            <Trash2 />
          </Button>
        )}
      </div>
      {a.connection_type === "api" && (
        <dl className="mt-3 space-y-1 text-xs text-muted-foreground">
          <div>Credentials: {a.credentials_configured ? `set (${a.credentials_hint}), updated ${timeAgo(a.credentials_updated_at)}` : "not set"}</div>
          <div>Last verified: {a.last_verified_at ? formatDate(a.last_verified_at) : "never"}</div>
          <div>Last sync: {a.last_sync_at ? formatDate(a.last_sync_at) : "never"}</div>
        </dl>
      )}
      {a.last_error && (
        <Alert tone="error" className="mt-3">
          {a.last_error}
        </Alert>
      )}
      <div className="mt-4 flex flex-wrap gap-2">
        {a.connection_type === "api" && can("admin") && (
          <>
            <Button variant="outline" size="sm" onClick={() => setEditing(true)}>
              <KeyRound /> Credentials
            </Button>
            <Button variant="outline" size="sm" onClick={() => verify.mutate()} loading={verify.isPending} disabled={!a.credentials_configured}>
              <ShieldCheck /> Test connection
            </Button>
          </>
        )}
        {a.connection_type === "api" && can("member") && (
          <Button size="sm" onClick={() => setSyncing(true)} disabled={!a.credentials_configured}>
            <RefreshCw /> Sync costs
          </Button>
        )}
      </div>
      {editing && <CredentialsDialog account={a} onClose={() => setEditing(false)} />}
      {syncing && <SyncDialog account={a} onClose={() => setSyncing(false)} />}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete “${a.name}”?`}
        description="The account and its stored credentials are deleted. Billing records already imported are kept; delete their imports separately if needed."
        onConfirm={() => remove.mutate()}
        loading={remove.isPending}
      />
    </Card>
  );
}

export default function Accounts() {
  useDocumentTitle("Cloud accounts");
  const { id, path, can } = useWorkspace();
  const [adding, setAdding] = useState(false);
  const q = useQuery({ queryKey: ["accounts", id], queryFn: () => api<CloudAccount[]>(path("/cloud-accounts")) });
  return (
    <>
      <PageHeader
        title="Cloud accounts"
        description="Connect AWS, Azure or Google Cloud billing APIs with read-only credentials, or keep accounts as labels for CSV imports."
        actions={
          can("admin") && (
            <Button onClick={() => setAdding(true)}>
              <Plus /> Add account
            </Button>
          )
        }
      />
      <Alert tone="info" className="mb-6">
        CloudCost only reads billing data. It never creates, stops, resizes or deletes cloud resources, and asks only for read-only permissions. Provider API connections are
        implemented against the documented APIs but have been tested with simulated responses only; CSV import is the fully tested path.
      </Alert>
      {q.isLoading ? (
        <Spinner />
      ) : q.error ? (
        <ErrorState error={q.error} />
      ) : q.data!.length === 0 ? (
        <EmptyState icon={<Cloud />} title="No cloud accounts" description="You can import billing CSV files without adding an account." />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {q.data!.map((a) => (
            <AccountCard key={a.id} a={a} />
          ))}
        </div>
      )}
      <AddAccountDialog open={adding} onOpenChange={setAdding} />
    </>
  );
}
