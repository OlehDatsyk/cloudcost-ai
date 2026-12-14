import { Bot, Calculator, Cloud, LineChart, ShieldCheck, TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { Logo } from "@/components/AppShell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/primitives";
import { useAuth } from "@/lib/auth";
import { useDocumentTitle, useMeta } from "@/lib/hooks";

const FEATURES = [
  { icon: Cloud, title: "Billing imports", text: "AWS Cost and Usage Reports, Azure cost details, Google Cloud billing exports and FOCUS files. Exact decimals, every currency kept apart, duplicates detected." },
  { icon: LineChart, title: "Dashboards & forecasts", text: "Costs by provider, service, region, account and tag. Forecasts that show their method, history, backtest accuracy and an 80 % range." },
  { icon: Calculator, title: "Budgets & alerts", text: "Monthly, service and account budgets with thresholds and projected overspend. Every alert shows the numbers behind it." },
  { icon: TriangleAlert, title: "Anomaly detection", text: "Robust statistics against weekday-aware baselines. Spikes, drops and new spend, each with its method, expected value and severity." },
  { icon: Bot, title: "Grounded AI analysis", text: "Summaries, change explanations, optimisation ideas and management reports that must cite your billing evidence." },
  { icon: ShieldCheck, title: "Read-only and secure", text: "Least-privilege, read-only provider access, encrypted credentials, workspace isolation and roles. Never changes cloud resources." },
];

export default function Landing() {
  useDocumentTitle(undefined);
  const { status } = useAuth();
  const meta = useMeta();
  return (
    <div className="min-h-screen bg-background">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex gap-2">
          {status === "authenticated" ? (
            <Button asChild>
              <Link to="/app">Open the app</Link>
            </Button>
          ) : (
            <>
              <Button variant="ghost" asChild>
                <Link to="/login">Sign in</Link>
              </Button>
              <Button asChild>
                <Link to="/register">Create account</Link>
              </Button>
            </>
          )}
        </nav>
      </header>
      <main className="mx-auto max-w-6xl px-6 pb-20">
        <section className="py-16 text-center sm:py-24">
          <h1 className="mx-auto max-w-3xl text-4xl font-semibold tracking-tight text-foreground sm:text-5xl">Know where your cloud money goes</h1>
          <p className="mx-auto mt-5 max-w-2xl text-lg text-muted-foreground">
            Bring AWS, Azure and Google Cloud billing data into one workspace. Track budgets, catch unusual spend early and forecast the month — using only your actual billing
            records.
          </p>
          <div className="mt-8 flex justify-center gap-3">
            <Button size="lg" asChild>
              <Link to={status === "authenticated" ? "/app" : "/register"}>Get started</Link>
            </Button>
          </div>
          {meta.data && (
            <p className="mt-6 text-sm text-muted-foreground">
              AI: {meta.data.ai.configured ? `${meta.data.ai.provider} is configured` : "not configured on this server (rule-based analysis still works)"}. Provider API
              connections are read-only.
            </p>
          )}
        </section>
        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <Card key={title} className="p-5">
              <Icon className="size-5 text-accent" aria-hidden />
              <h2 className="mt-3 font-semibold text-foreground">{title}</h2>
              <p className="mt-1 text-sm text-muted-foreground">{text}</p>
            </Card>
          ))}
        </section>
      </main>
      <footer className="border-t border-border py-6 text-center text-xs text-muted-foreground">CloudCost AI · MIT licensed · Forecasts are estimates, not bills.</footer>
    </div>
  );
}
