import { describe, expect, it } from "vitest";
import { filenameFromDisposition } from "@/lib/api";
import { exactMoney, money, monthLabel, pct, seriesColor, signedMoney } from "@/lib/format";
import { qs } from "@/lib/hooks";

describe("money formatting", () => {
  it("formats in the record's own currency and never converts", () => {
    expect(money("1234.5", "GBP")).toContain("1,234.50");
    expect(money("1234.5", "GBP")).toContain("£");
    expect(money("10", "USD")).toContain("$");
    expect(money("10", "JPY")).toContain("¥");
    expect(money(null, "GBP")).toBe("—");
  });
  it("keeps the exact stored value available", () => {
    expect(exactMoney("12.3456789", "USD")).toBe("12.3456789 USD");
  });
  it("signs changes", () => {
    expect(signedMoney("5", "GBP").startsWith("+")).toBe(true);
    expect(signedMoney("-5", "GBP").startsWith("−")).toBe(true);
    expect(pct(12.345)).toBe("+12.3 %");
    expect(pct(null)).toBe("—");
  });
  it("labels months in UTC", () => {
    expect(monthLabel("2026-01")).toMatch(/2026/);
  });
});

describe("series colours", () => {
  it("follow the series name, not its rank, and fold extras into Other", () => {
    const order = ["aws", "azure", "gcp"];
    expect(seriesColor("azure", order)).toBe("var(--series-2)");
    expect(seriesColor("Other", order)).toBe("var(--series-other)");
    const many = Array.from({ length: 10 }, (_, i) => `s${i}`);
    expect(seriesColor("s9", many)).toBe("var(--series-other)");
  });
});

describe("helpers", () => {
  it("builds query strings without empty values", () => {
    expect(qs({ currency: "GBP", service: "", start: null, limit: 5 })).toBe("?currency=GBP&limit=5");
    expect(qs({})).toBe("");
  });
  it("reads download filenames", () => {
    expect(filenameFromDisposition('attachment; filename="cloudcost_records.csv"')).toBe("cloudcost_records.csv");
  });
});
