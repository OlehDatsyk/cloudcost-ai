/**
 * Money formatting. The API sends exact decimal strings; these helpers only format them for display (rounded to
 * the currency's usual decimals). The exact value is always available as a tooltip via `exactMoney`.
 */

const cache = new Map<string, Intl.NumberFormat>();

function formatter(currency: string, compact: boolean): Intl.NumberFormat {
  const key = `${currency}:${compact}`;
  let f = cache.get(key);
  if (!f) {
    try {
      f = new Intl.NumberFormat(undefined, {
        style: "currency",
        currency,
        notation: compact ? "compact" : "standard",
        maximumFractionDigits: compact ? 1 : 2,
        minimumFractionDigits: compact ? 0 : 2,
      });
    } catch {
      f = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2, minimumFractionDigits: 2 });
    }
    cache.set(key, f);
  }
  return f;
}

export function money(value: string | number | null | undefined, currency: string, opts: { compact?: boolean } = {}): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(n)) return String(value);
  return formatter(currency, !!opts.compact).format(n);
}

/** The exact stored amount, e.g. "12.3456789 USD". */
export function exactMoney(value: string | null | undefined, currency: string): string {
  return value === null || value === undefined ? "" : `${value} ${currency}`;
}

export function signedMoney(value: string | number | null | undefined, currency: string): string {
  if (value === null || value === undefined) return "—";
  const n = Number(value);
  const s = money(Math.abs(n), currency);
  return n > 0 ? `+${s}` : n < 0 ? `−${s}` : s;
}

export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)} %`;
}

export function share(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : `${value.toFixed(1)} %`;
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m) return iso;
  const date = new Date(Date.UTC(y, m - 1, d || 1));
  return date.toLocaleDateString(undefined, d ? { day: "numeric", month: "short", timeZone: "UTC" } : { month: "short", year: "numeric", timeZone: "UTC" });
}

export function monthLabel(ym: string): string {
  const [y, m] = ym.split("-").map(Number);
  if (!y || !m) return ym;
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
}

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

export const PROVIDER_LABEL: Record<string, string> = { aws: "AWS", azure: "Azure", gcp: "Google Cloud", mixed: "Several", "": "—" };

/**
 * Categorical series colours, in fixed order (validated palette; separate light and dark steps live in index.css).
 * A series keeps its slot by name, never by rank; anything past eight series is folded into "Other".
 */
export const SERIES_COLORS = Array.from({ length: 8 }, (_, i) => `var(--series-${i + 1})`);
export const OTHER_COLOR = "var(--series-other)";

export function seriesColor(name: string, order: string[]): string {
  if (name === "Other") return OTHER_COLOR;
  const i = order.indexOf(name);
  return i >= 0 && i < SERIES_COLORS.length ? SERIES_COLORS[i] : OTHER_COLOR;
}
