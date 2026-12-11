import { useCallback, useEffect, useState } from "react";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type Opts = { method?: string; body?: unknown; form?: FormData };

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  // The custom header is our CSRF guard: the server rejects state-changing calls without it.
  const headers: Record<string, string> = { "x-requested-with": "esn" };
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, { method: opts.method ?? (body ? "POST" : "GET"), headers, body, credentials: "same-origin" });
  if (r.status === 401 && !path.startsWith("/api/me")) window.dispatchEvent(new Event("esn:signed-out"));
  const isJson = (r.headers.get("content-type") || "").includes("json");
  const data = isJson ? await r.json() : await r.text();
  if (!r.ok) {
    const d = isJson ? data.detail : data;
    throw new ApiError(r.status, message(d, r.statusText));
  }
  return data as T;
}

/** Send a form and report progress, which fetch can't do. Recordings can be hundreds of megabytes. */
export function upload<T = any>(path: string, form: FormData, onProgress: (percent: number) => void): Promise<T> {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    x.open("POST", path);
    x.setRequestHeader("x-requested-with", "esn");
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    x.onerror = () => fail(new Error("The upload was interrupted. Check your connection and try again."));
    x.onload = () => {
      let d: any = null;
      try { d = JSON.parse(x.responseText); } catch { /* a proxy's own error page */ }
      if (x.status === 401) window.dispatchEvent(new Event("esn:signed-out"));
      if (x.status < 300 && d) ok(d);
      else fail(new ApiError(x.status, message(d?.detail, x.status === 413 ? "That file is too large." : `Upload failed (${x.status}).`)));
    };
    x.send(form);
  });
}

const message = (d: unknown, fallback: string) => (Array.isArray(d) ? d.map((x: any) => x.msg.replace(/^Value error, /, "")).join("; ") : String(d || fallback));

/** Load data for a component; `reload()` refetches. */
export function useApi<T = any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(() => {
    if (!path) return Promise.resolve();
    setLoading(true);
    return api<T>(path)
      .then((d) => { setData(d); setError(null); })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}

// ---- tiny router (history API; the server falls back to index.html for deep links)
export function navigate(to: string) {
  history.pushState(null, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
  window.scrollTo(0, 0);
}

export function usePath() {
  const [path, setPath] = useState(location.pathname);
  useEffect(() => {
    const on = () => setPath(location.pathname);
    addEventListener("popstate", on);
    return () => removeEventListener("popstate", on);
  }, []);
  return path;
}

/** "2026-12-10" is a calendar day, not midnight in London: read it in the viewer's own time zone. */
const day = (iso: string) => new Date(iso.length === 10 ? `${iso}T00:00` : iso);
export const isoDay = (d: Date) => d.toLocaleDateString("en-CA"); // YYYY-MM-DD, local
export const overdue = (due: string | null) => !!due && due < isoDay(new Date());
export const fmtDay = (iso: string) => {
  const d = day(iso), ago = Math.round((day(isoDay(new Date())).getTime() - day(isoDay(d)).getTime()) / 864e5);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  if (ago === -1) return "Tomorrow";
  return d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long",
    year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
};
export const fmtDate = (iso: string) =>
  day(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
export const fmtTime = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
export const fmtClock = (s: number) => {
  const t = Math.floor(s);
  const mm = String(Math.floor(t / 60) % 60).padStart(2, "0");
  const ss = String(t % 60).padStart(2, "0");
  return t >= 3600 ? `${Math.floor(t / 3600)}:${mm}:${ss}` : `${mm}:${ss}`;
};
export const fmtMinutes = (s: number) => (s ? `${Math.max(1, Math.round(s / 60))} min` : "");

export const LANGS: [string, string][] = [["en", "English"], ["hi", "Hindi"], ["ta", "Tamil"], ["te", "Telugu"],
  ["kn", "Kannada"], ["mr", "Marathi"], ["bn", "Bengali"], ["de", "German"], ["fr", "French"], ["ja", "Japanese"]];
