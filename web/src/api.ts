import { useCallback, useEffect, useRef, useState } from "react";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type Opts = { method?: string; body?: unknown; piece?: Blob };

const unreachable = () => { throw new ApiError(0, "Can't reach the server. Check your connection; this page tries again by itself."); };

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  // The custom header is our CSRF guard: the server rejects state-changing calls without it.
  const headers: Record<string, string> = { "x-requested-with": "esn" };
  let body: BodyInit | undefined;
  if (opts.piece) {
    headers["content-type"] = "application/octet-stream";
    body = opts.piece;
  } else if (opts.body !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, { method: opts.method ?? (body ? "POST" : "GET"), headers, body, credentials: "same-origin",
    signal: opts.piece && AbortSignal.timeout(600_000) }).catch(unreachable); // long enough for 4 MB on a very slow line, but a dead one must end
  if (r.status === 401) window.dispatchEvent(new Event("esn:signed-out"));
  const isJson = (r.headers.get("content-type") || "").includes("json");
  const data = await (isJson ? r.json() : r.text()).catch(unreachable);
  // Not JSON: a proxy's own error page, or a crash.
  if (!r.ok) throw new ApiError(r.status, message(isJson && data.detail, "The server can't answer right now. Try again in a minute."));
  return data as T;
}

const PIECE = 4 << 20; // the server takes 5 MB at most

/** Keep trying for about three minutes: a lost connection, a server restart or many files at once must not end an upload. */
async function patiently<T>(call: () => Promise<T>, waiting: () => void): Promise<T> {
  for (let n = 0; ; n++) {
    try { return await call(); } catch (e) {
      if (n > 13 || !(e instanceof ApiError) || ![0, 429, 502, 503, 504].includes(e.status)) throw e;
      waiting();
      await new Promise((ok) => setTimeout(ok, Math.min(2 ** n, 15) * 1000));
    }
  }
}

/** Upload a recording in pieces and create its meeting. `onProgress` gets a percentage, or null while the server doesn't answer. */
export async function sendRecording(f: File, details: object, onProgress: (percent: number | null) => void): Promise<number> {
  const slot = `upload:${f.name}:${f.size}:${f.lastModified}`; // choosing the same file again goes on where it stopped
  const key: string = (localStorage[slot] ??= Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join(""));
  const lost = () => onProgress(null);
  let { size } = await patiently(() => api(`/api/uploads/${key}`), lost);
  while (size < f.size) {
    const at = size;
    onProgress(Math.floor((at / f.size) * 100));
    ({ size } = await patiently(() => api(`/api/uploads/${key}?at=${at}`, { method: "PUT", piece: f.slice(at, at + PIECE) }), lost));
  }
  onProgress(100);
  const m = await patiently(() => api("/api/meetings", { body: { ...details, upload: key, filename: f.name, size: f.size } }), lost);
  localStorage.removeItem(slot);
  return m.id;
}

const message = (d: unknown, fallback: string) => (Array.isArray(d) ? d.map((x: any) => x.msg.replace(/^Value error, /, "")).join("; ") : String(d || fallback));

/** Load data for a component; `reload()` refetches. */
export function useApi<T = any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [down, setDown] = useState(false); // the server couldn't be reached, as opposed to saying no
  const current = useRef(path);
  current.current = path;
  const reload = useCallback(() => {
    if (!path) return Promise.resolve();
    setLoading(true);
    return api<T>(path)
      .then((d) => { if (current.current === path) { setData(d); setError(null); setDown(false); } }) // not a late answer to an earlier question
      .catch((e) => { setError(e.message); setDown(e.status === 0); })
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => { reload(); }, [reload]);
  useEffect(() => { // back by itself once the server answers again, so nobody has to reload the page
    if (!down) return;
    const t = setInterval(reload, 10_000);
    addEventListener("online", reload);
    return () => { clearInterval(t); removeEventListener("online", reload); };
  }, [down, reload]);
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
/** Now, as a date-and-time field takes it: the viewer's own time, with no zone. */
export const localNow = () => `${isoDay(new Date())}T${new Date().toTimeString().slice(0, 5)}`;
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
