import { useEffect, useState } from "react";
import { fmtClock, fmtMinutes, fmtTime } from "./api";

export type ProgressData = { steps: [string, string][]; audio_s?: number; speech_s?: number; reused?: boolean; kept?: boolean;
  economy?: boolean; retry_at?: string };
type M = { status: string; source: string; progress: ProgressData | null; ahead: number | null; now: string };

/** What each step is called while it runs. The meeting list shows it instead of "Processing". */
export const STEP: Record<string, string> = { fetching: "Fetching the recording", preparing: "Preparing audio", transcribing: "Transcribing",
  notes: "Writing notes", ready: "Ready", retry: "Trying again" };

type Row = { key: string; label: string; state: "done" | "now" | "failed" | "todo"; time?: string; detail?: string };
const SAY = { done: ", done", now: ", in progress", failed: ", stopped here", todo: ", not started yet" };
const len = (s: number) => (s < 60 ? `${Math.round(s)} s` : fmtMinutes(s));
const secs = (iso: string) => Date.parse(iso) / 1000;

/** Each step of turning a recording into notes, as it happens. */
export default function Progress({ m }: { m: M }) {
  const live = m.status === "processing";
  const [skew, setSkew] = useState(0); // timers follow the server's clock, which this computer's may not match
  const [, tick] = useState(0);
  useEffect(() => setSkew(secs(m.now) - Date.now() / 1000), [m.now]);
  const ticking = live || m.status === "recording";
  useEffect(() => {
    if (!ticking) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [ticking]);

  const p = m.progress ?? { steps: [] };
  const clock = Date.now() / 1000 + skew;
  const steps = live || m.status === "failed" ? p.steps : []; // queued again: the earlier list is history
  const rows: Row[] = [{ key: "uploaded", label: "Uploaded", state: "done" }];
  if (m.source === "bot") {
    const at = (k: string) => p.steps.find(([s]) => s === k)?.[1];
    const fetched = at("fetching"); // the call has ended
    const early = m.status === "scheduled" || (m.status === "recording" && !fetched);
    const noFile = m.status === "failed" && steps.every(([s]) => s === "recording" || s === "fetching"); // no recording came
    const neverIn = noFile && !at("recording"); // the notetaker was never let in, or never heard from
    rows.splice(0, 1,
      { key: "scheduled", label: "Scheduled", state: m.status === "scheduled" ? "now" : "done" },
      { key: "recording", label: "Recording", state: m.status === "scheduled" ? "todo" : early ? "now" : neverIn ? "failed" : "done",
        detail: neverIn ? "Stopped here" : undefined },
      { key: "fetching", label: STEP.fetching, state: early || neverIn ? "todo" : m.status === "recording" ? "now" : noFile ? "failed" : "done",
        detail: noFile && !neverIn ? "Stopped here" : undefined,
        time: m.status === "recording" && fetched ? fmtClock(Math.max(0, clock - secs(fetched))) : undefined });
  }
  if (m.status === "queued")
    rows.push({ key: "line", label: "Waiting in line", state: "now",
      detail: m.ahead ? `${m.ahead} recording${m.ahead === 1 ? "" : "s"} ahead of this one` : "Next in line" });
  for (const key of (p.reused || p.kept) && steps.length ? ["reused", "notes", "ready"] : ["preparing", "transcribing", "notes", "ready"]) {
    if (key === "reused") {
      rows.push({ key, state: "done", label: p.reused ? "Transcript reused from an identical recording, no charge"
        : "Transcript kept from before, no charge" });
      continue;
    }
    const i = steps.findIndex(([s]) => s === key);
    const next = steps[i + 1]?.[1];
    const state = i < 0 ? "todo" : next ? "done" : live ? "now" : "failed";
    const waiting = state === "now" && p.retry_at; // it stopped, and the worker tries again soon
    const took = i < 0 || state === "failed" || key === "ready" || waiting ? undefined : (next ? secs(next) : clock) - secs(steps[i][1]);
    const cut = (p.audio_s ?? 0) - (p.speech_s ?? 0);
    rows.push({ key, label: STEP[key], state, time: took === undefined ? undefined : fmtClock(Math.max(0, took)),
      detail: i < 0 ? undefined : state === "failed" ? "Stopped here"
        : waiting ? `That didn't work. Trying again ${secs(p.retry_at!) > clock ? `at ${fmtTime(p.retry_at!)}` : "shortly"}`
        : key === "preparing" && p.audio_s ? `${len(p.audio_s)} recording${cut >= 1 ? `, ${len(cut)} of silence removed` : ""}`
        : key === "notes" && p.economy ? "Economy mode: notes can take a few hours" : undefined });
  }
  const current = rows.find((r) => r.state === "now" || r.state === "failed");
  return (<>
    <ol className="steps">
      {rows.map((r) => (
        <li key={r.key} className={r.state} aria-current={r.state === "now" ? "step" : undefined}>
          <span className="smark" aria-hidden="true">{r.state === "done" ? "✓" : r.state === "failed" ? "✕" : ""}</span>
          <span className="slabel">{r.label}{r.state === "now" && r.key !== "scheduled" && "…"}<span className="sr-only">{SAY[r.state]}</span></span>
          {r.time && <span className="stime">{r.time}</span>}
          {r.detail && <span className="sdetail">{r.detail}</span>}
        </li>
      ))}
    </ol>
    <p className="sr-only" role="status">{current ? current.label + SAY[current.state] : ""}</p>
  </>);
}
