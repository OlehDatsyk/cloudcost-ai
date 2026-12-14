import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { useSearchParams } from "react-router";
import { api } from "./api";
import { useWorkspace } from "./auth";
import type { CurrencyInfo, Meta } from "./types";

export function usePublicConfig() {
  return useQuery({
    queryKey: ["public-config"],
    queryFn: () => api<{ registration_enabled: boolean }>("/api/auth/config", { auth: false }),
    staleTime: Infinity,
  });
}

/** Server capabilities: AI configuration, providers, import formats and limits. */
export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/api/meta", { auth: false }), staleTime: 5 * 60_000 });
}

export function useDocumentTitle(title: string | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · CloudCost AI` : "CloudCost AI";
  }, [title]);
}

const CURRENCY_KEY = "cc.currency";

function stored(workspaceId: string): string | null {
  try {
    return localStorage.getItem(`${CURRENCY_KEY}.${workspaceId}`);
  } catch {
    return null;
  }
}

/**
 * The currency every cost view reports in. Amounts in different currencies are never added together and never
 * converted, so a workspace with several currencies is always viewed one currency at a time.
 */
export function useCurrency() {
  const { id, path } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const list = useQuery({
    queryKey: ["currencies", id],
    queryFn: () => api<CurrencyInfo[]>(path("/costs/currencies")),
  });
  const codes = (list.data ?? []).map((c) => c.currency);
  const requested = params.get("currency") ?? stored(id);
  const currency = requested && codes.includes(requested) ? requested : (codes[0] ?? null);
  const setCurrency = (code: string) => {
    try {
      localStorage.setItem(`${CURRENCY_KEY}.${id}`, code);
    } catch {
      /* private mode */
    }
    const next = new URLSearchParams(params);
    next.set("currency", code);
    setParams(next, { replace: true });
  };
  return { currency, currencies: list.data ?? [], setCurrency, isLoading: list.isLoading, error: list.error };
}

/** Build a query string, skipping empty values. */
export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}
