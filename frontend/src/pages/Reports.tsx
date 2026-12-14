import { FileSpreadsheet, FileText } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { CurrencyPicker, MultiCurrencyNote, NeedsData } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Card, Input, PageHeader, Select } from "@/components/ui/primitives";
import { downloadFile, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { qs, useDocumentTitle } from "@/lib/hooks";

const REPORTS = [
  { id: "summary", file: "summary.md", title: "Cost summary (Markdown)", text: "Totals, credits, tax, cost by service with the previous period, and the largest changes.", icon: FileText },
  { id: "breakdown", file: "breakdown.csv", title: "Breakdown (CSV)", text: "Net cost per service, provider, account, region or resource with share and change.", icon: FileSpreadsheet },
  { id: "monthly", file: "monthly.csv", title: "Monthly by service (CSV)", text: "Cost, credits, tax and net per month and service.", icon: FileSpreadsheet },
  { id: "records", file: "records.csv", title: "All billing records (CSV)", text: "Every matching record with exact amounts, tags and the import it came from (up to 500,000 rows).", icon: FileSpreadsheet },
];

function ReportsBody({ currency }: { currency: string }) {
  const { path, can } = useWorkspace();
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [dimension, setDimension] = useState("service");
  const [busy, setBusy] = useState<string | null>(null);
  const download = async (id: string, file: string) => {
    setBusy(id);
    try {
      await downloadFile(path(`/reports/${file}${qs({ currency, start, end, dimension: id === "breakdown" ? dimension : undefined })}`), `cloudcost_${file}`);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };
  if (!can("member")) return <Alert tone="info">Viewers can see dashboards but not export data. Ask an admin for the member role.</Alert>;
  return (
    <>
      <Card className="mb-6 flex flex-wrap items-center gap-3 p-3 text-sm">
        <label className="flex items-center gap-2 text-muted-foreground">
          From <Input type="date" value={start} onChange={(e) => setStart(e.target.value)} className="w-auto" aria-label="Start date" />
        </label>
        <label className="flex items-center gap-2 text-muted-foreground">
          to <Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} className="w-auto" aria-label="End date" />
        </label>
        <span className="text-xs text-muted-foreground">Leave empty for all data (the summary defaults to the latest month).</span>
      </Card>
      <div className="grid gap-4 md:grid-cols-2">
        {REPORTS.map((r) => (
          <Card key={r.id} className="flex flex-col p-5">
            <r.icon className="size-5 text-accent" aria-hidden />
            <h2 className="mt-3 font-semibold">{r.title}</h2>
            <p className="mt-1 flex-1 text-sm text-muted-foreground">{r.text}</p>
            <div className="mt-4 flex gap-2">
              {r.id === "breakdown" && (
                <Select value={dimension} onChange={(e) => setDimension(e.target.value)} className="w-auto" aria-label="Breakdown dimension">
                  {["service", "provider", "account", "region", "resource", "charge_type"].map((d) => (
                    <option key={d} value={d}>
                      By {d.replace("_", " ")}
                    </option>
                  ))}
                </Select>
              )}
              <Button onClick={() => download(r.id, r.file)} loading={busy === r.id}>
                Download
              </Button>
            </div>
          </Card>
        ))}
      </div>
      <p className="mt-6 text-xs text-muted-foreground">
        Exports contain {currency} records only and exact decimal amounts. Text cells that a spreadsheet could run as a formula are prefixed with an apostrophe.
      </p>
    </>
  );
}

export default function Reports() {
  useDocumentTitle("Reports");
  return (
    <>
      <PageHeader title="Reports" description="Download summaries and exports of your billing data." actions={<CurrencyPicker />} />
      <MultiCurrencyNote />
      <NeedsData>{(currency) => <ReportsBody currency={currency} />}</NeedsData>
    </>
  );
}
