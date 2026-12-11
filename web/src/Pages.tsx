import { useState } from "react";
import { api, fmtDate, fmtTime, useApi } from "./api";
import { A, type Me } from "./App";

export type Cite = { key: string; meeting_id: number; segment: number | null };
export type QA = { answer: string; citations: Cite[] };

const href = (c: Cite) => `/meetings/${c.meeting_id}${c.segment !== null ? `#s${c.segment}` : ""}`;

/** Answer text with its [m12:40] markers turned into links to the exact transcript line. */
export function Answer({ qa, onCite }: { qa: QA; onCite?: (c: Cite) => void }) {
  const byKey = new Map(qa.citations.map((c) => [c.key, c]));
  const n = new Map(qa.citations.map((c, i) => [c.key, i + 1]));
  const parts = qa.answer.split(/\[(m\d+:\w+)\]/g);
  return (
    <div className="answer" aria-live="polite">
      <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>
        {parts.map((p, i) => {
          const c = i % 2 ? byKey.get(p) : undefined;
          if (i % 2 === 0) return p;
          if (!c) return null;
          return onCite
            ? <button key={i} type="button" className="ref" onClick={() => onCite(c)} aria-label={`Source ${n.get(p)}`}>{n.get(p)}</button>
            : <A key={i} to={href(c)} className="ref" aria-label={`Source ${n.get(p)}`}>{n.get(p)}</A>;
        })}
      </p>
      {qa.citations.some((c) => !qa.answer.includes(`[${c.key}]`)) && (
        <p className="small muted" style={{ margin: "6px 0 0" }}>Sources:
          {qa.citations.filter((c) => !qa.answer.includes(`[${c.key}]`)).map((c) => onCite
            ? <button key={c.key} type="button" className="ref" onClick={() => onCite(c)} aria-label={`Source ${n.get(c.key)}`}>{n.get(c.key)}</button>
            : <A key={c.key} to={href(c)} className="ref" aria-label={`Source ${n.get(c.key)}`}>{n.get(c.key)}</A>)}
        </p>
      )}
      {qa.citations.length === 0 && <p className="small muted" style={{ margin: "6px 0 0" }}>No source in your meetings supports an answer.</p>}
    </div>
  );
}

export function AskPage() {
  const [q, setQ] = useState("");
  const [thread, setThread] = useState<{ q: string; a: QA }[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const go = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try { const a = await api<QA>("/api/ask", { body: { question: q } }); setThread([{ q, a }, ...thread]); setQ(""); }
    catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <>
      <h1>Ask</h1>
      <p className="muted">Answers come only from meetings you can open, with a link to each source.</p>
      <form className="ask-bar" onSubmit={go}>
        <label htmlFor="aq" className="sr-only">Question</label>
        <input id="aq" value={q} onChange={(e) => setQ(e.target.value)} required minLength={2}
          placeholder="What did we promise the customer about the March release?" />
        <button className="primary" disabled={busy}>{busy ? "Thinking…" : "Ask"}</button>
      </form>
      {err && <p className="error">{err}</p>}
      {thread.map((t, i) => (
        <div key={thread.length - i} style={{ marginTop: 18 }}>
          <h3>{t.q}</h3>
          <Answer qa={t.a} />
        </div>
      ))}
    </>
  );
}

type Task = { meeting_id: number; meeting: string; index: number; task: string; owner: string; due: string | null; mine: boolean };

export function TasksPage() {
  const { data, error } = useApi<Task[]>("/api/action-items");
  const mine = data?.filter((t) => t.mine) ?? [];
  const rest = data?.filter((t) => !t.mine) ?? [];
  const overdue = (d: string | null) => !!d && d < new Date().toISOString().slice(0, 10);
  const Table = ({ rows }: { rows: Task[] }) => (
    <table>
      <thead><tr><th>Task</th><th>Owner</th><th>Due</th><th>Meeting</th></tr></thead>
      <tbody>{rows.map((t) => (
        <tr key={`${t.meeting_id}-${t.index}`}>
          <td>{t.task}</td><td>{t.owner || "Unassigned"}</td>
          <td className={overdue(t.due) ? "danger" : ""}>{t.due ? fmtDate(t.due) : ""}{overdue(t.due) ? " (overdue)" : ""}</td>
          <td><A to={`/meetings/${t.meeting_id}`}>{t.meeting}</A></td>
        </tr>
      ))}</tbody>
    </table>
  );
  return (
    <>
      <h1>My tasks</h1>
      <p className="muted">Open action items from your meetings. Tick them off on the meeting page.</p>
      {error && <p className="error">{error}</p>}
      <h2 style={{ marginTop: 20 }}>Assigned to you</h2>
      {data && (mine.length ? <div className="list"><Table rows={mine} /></div> : <p className="muted">Nothing assigned to you.</p>)}
      {rest.length > 0 && <><h2 style={{ marginTop: 28 }}>Everyone else's, from your meetings</h2><div className="list"><Table rows={rest} /></div></>}
    </>
  );
}

type Ev = { id: number; title: string; start: string; end: string; platform: string | null; join_url: string | null;
  record: boolean; meeting_id: number | null; attendees: number };

export function CalendarPage({ me }: { me: Me }) {
  const { data, error, reload } = useApi<Ev[]>("/api/calendar");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = (p: Promise<unknown>) => p.then(reload).catch((x) => setErr(x.message));

  const schedule = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true); setErr(null);
    try {
      await api("/api/calendar/events", { body: {
        title: f.get("title"), start: new Date(String(f.get("start"))).toISOString(), minutes: Number(f.get("minutes")),
        attendees: String(f.get("attendees") || "").split(/[,;\s]+/).filter(Boolean), record: f.get("record") === "on" } });
      e.currentTarget?.reset();
      reload();
    } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };

  if (!me.calendar_connected) return (
    <>
      <h1>Calendar</h1>
      <div className="panel" style={{ marginTop: 18 }}>
        <h2>Connect your calendar</h2>
        <p className="muted">Sign in with Microsoft or Google so the notetaker can join your Teams, Meet and Zoom meetings automatically.</p>
        <div className="row"><a className="btn primary" href="/auth/login/microsoft">Connect Microsoft 365</a><a className="btn" href="/auth/login/google">Connect Google</a></div>
      </div>
    </>
  );

  return (
    <>
      <div className="spread">
        <div><h1>Calendar</h1><p className="muted">Choose which upcoming meetings the notetaker joins.</p></div>
        <button onClick={() => run(api("/api/calendar/sync", { method: "POST" }))}>Refresh from calendar</button>
      </div>
      {(error || err) && <p className="error">{error || err}</p>}
      {me.auto_join === "off" && <p className="note">Your organisation has turned the notetaker off, so meetings can't be recorded.</p>}
      <div className="list" style={{ marginTop: 16 }}>
        {data?.length === 0 && <div className="empty">No upcoming meetings in the next two weeks.</div>}
        {data?.map((e) => (
          <div key={e.id} className="mrow">
            <div className="mdate"><strong>{fmtDate(e.start)}</strong>{fmtTime(e.start)}</div>
            <div>
              <div className="mtitle">{e.meeting_id ? <A to={`/meetings/${e.meeting_id}`}>{e.title}</A> : e.title}</div>
              <div className="msum">{e.platform ? `${e.platform === "meet" ? "Google Meet" : e.platform === "teams" ? "Teams" : "Zoom"}, ${e.attendees} attendees` : "No online meeting link"}</div>
            </div>
            <div className="mmeta">
              {e.platform && (
                <label className="check" style={{ margin: 0 }}>
                  <input type="checkbox" checked={e.record} disabled={me.auto_join === "off"}
                    onChange={() => { setErr(null); run(api(`/api/calendar/${e.id}/record`, { body: { record: !e.record } }).then((r) => setErr(r.note))); }} />
                  Record
                </label>
              )}
              {e.meeting_id && <span>One notetaker for everyone</span>}
            </div>
          </div>
        ))}
      </div>

      <form className="panel" style={{ marginTop: 28 }} onSubmit={schedule}>
        <h2>Schedule a meeting</h2>
        <p className="small muted">Creates a {me.email.endsWith("gmail.com") ? "Google Meet" : "Teams or Meet"} meeting in your calendar and invites attendees.</p>
        <div className="form-grid">
          <div><label htmlFor="ct">Title</label><input id="ct" name="title" required maxLength={300} /></div>
          <div><label htmlFor="cs">Starts</label><input id="cs" name="start" type="datetime-local" required /></div>
          <div><label htmlFor="cm">Length</label>
            <select id="cm" name="minutes" defaultValue="30">{[15, 30, 45, 60, 90].map((m) => <option key={m} value={m}>{m} minutes</option>)}</select></div>
          <div><label htmlFor="ca">Attendees' emails</label><input id="ca" name="attendees" placeholder={`team@${me.org.domain}`} /></div>
        </div>
        <label className="check" style={{ marginTop: 14 }}><input type="checkbox" name="record" defaultChecked disabled={me.auto_join === "off"} /> Send the notetaker</label>
        <button className="primary" disabled={busy} style={{ marginTop: 12 }}>{busy ? "Scheduling…" : "Schedule meeting"}</button>
      </form>
    </>
  );
}
