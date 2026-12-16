import { useState } from "react";
import { api, fmtDate, fmtDay, fmtTime, overdue, useApi } from "./api";
import { A, Band, notetakerOff, recordOff, Wait, type Me } from "./App";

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
  const { data: some } = useApi<unknown[]>("/api/meetings?limit=1"); // none yet: nothing to answer from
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
      <Band title="Ask" sub="Answers come only from meetings you can open, with a link to each source.">
        <form className="ask-bar" onSubmit={go}>
          <label htmlFor="aq" className="sr-only">Question</label>
          <input id="aq" value={q} onChange={(e) => setQ(e.target.value)} required minLength={2} maxLength={1000}
            placeholder="What did we promise the customer about the March release?" />
          <button className="lime" disabled={busy}>{busy ? "Thinking…" : "Ask"}</button>
        </form>
      </Band>
      <div className="wrap">
        {err && <p className="error" role="alert">{err}</p>}
        {thread.length === 0 && some?.length === 0 && (
          <div className="empty">
            <h2>No meetings to ask about yet</h2>
            <p>Answers come from your own meetings. <A to="/">Upload a recording or send the notetaker</A>, then ask here.</p>
          </div>
        )}
        {thread.length === 0 && !!some?.length && (
          <div className="try">
            <h2>Try one of these</h2>
            {["What did we decide about the release date?", "What is still blocked, and on whom?", "Which questions were left open this week?"].map((x) => (
              <button key={x} onClick={() => { setQ(x); document.getElementById("aq")?.focus(); }}>{x}</button>
            ))}
          </div>
        )}
        {thread.map((t, i) => (
          <section key={thread.length - i} className="qa">
            <h2>{t.q}</h2>
            <Answer qa={t.a} />
          </section>
        ))}
      </div>
    </>
  );
}

export type Task = { meeting_id: number; meeting: string; index: number; task: string; owner: string; due: string | null; due_text: string | null; due_time: string | null; mine: boolean; can_tick: boolean };

/** Open tasks, ticked off in place. A ticked one stays on the page, so a wrong tick can be undone. */
export function TaskList({ tasks }: { tasks: Task[] }) {
  const [done, setDone] = useState<Record<string, boolean>>({});
  const [err, setErr] = useState<string | null>(null);
  const key = (t: Task) => `${t.meeting_id}-${t.index}`;
  const tick = async (t: Task) => {
    const v = !done[key(t)];
    setErr(null); setDone((d) => ({ ...d, [key(t)]: v }));
    try { await api(`/api/meetings/${t.meeting_id}/action-items/${t.index}`, { method: "PATCH", body: { was: t.task, done: v } }); }
    catch (x: any) { setErr(x.message); setDone((d) => ({ ...d, [key(t)]: !v })); }
  };
  return (<>
    {err && <p className="error" role="alert">{err}</p>}
    <ul className="tasks">{tasks.map((t) => (
      <li key={key(t)} className={`task ${done[key(t)] ? "done" : ""}`}>
        <input type="checkbox" checked={!!done[key(t)]} disabled={!t.can_tick} onChange={() => tick(t)} aria-label={`Mark “${t.task}” done`}
          title={t.can_tick ? undefined : "Only its owner or someone who can edit the meeting can tick this off"} />
        <div>
          <div className="ttext">{t.task}</div>
          <div className="tmeta">
            {!t.mine && <b>{t.owner || "Unassigned"}</b>}
            {t.due ? <Due due={t.due} time={t.due_time} done={done[key(t)]} /> : t.due_text && <span>Deadline as said: “{t.due_text}”</span>}
            <A to={`/meetings/${t.meeting_id}`}>{t.meeting}</A>
          </div>
        </div>
      </li>
    ))}</ul>
  </>);
}

export function TasksPage() {
  const { data, error } = useApi<Task[]>("/api/action-items");
  const mine = data?.filter((t) => t.mine) ?? [];
  const rest = data?.filter((t) => !t.mine) ?? [];
  return (
    <>
      <Band title="My tasks" sub="Open tasks from your last 100 meetings." />
      <div className="wrap">
        {error && <p className="error" role="alert">{error}</p>}
        {!data && !error && <Wait rows={4} />}
        {data && <section className="day">
          <h2>Assigned to you</h2>
          {mine.length ? <TaskList tasks={mine} /> : <p className="muted">Nothing open. Tasks appear here when someone gives you one in a meeting.</p>}
        </section>}
        {rest.length > 0 && <section className="day"><h2>Assigned to others</h2><TaskList tasks={rest} /></section>}
      </div>
    </>
  );
}

export const Due = ({ due, time, done }: { due: string; time?: string | null; done?: boolean }) => {
  const when = fmtDate(due) + (time ? `, ${time}` : "");
  return overdue(due) && !done ? <span className="late">Overdue, was due {when}</span> : <span>Due {when}</span>;
};

export type Ev = { id: number; title: string; start: string; end: string; platform: string | null; join_url: string | null;
  record: boolean; meeting_id: number | null; attendees: number };

export function CalendarPage({ me }: { me: Me }) {
  const { data, error, reload } = useApi<Ev[]>("/api/calendar");
  const { data: sso } = useApi<{ microsoft: boolean; google: boolean }>("/auth/providers");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const off = notetakerOff(me);
  const run = (p: Promise<unknown>) => p.then(reload).catch((x) => setErr(x.message));

  const schedule = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget; // React clears currentTarget once we await
    const f = new FormData(form);
    setBusy(true); setErr(null);
    try {
      await api("/api/calendar/events", { body: {
        title: f.get("title"), start: new Date(String(f.get("start"))).toISOString(), minutes: Number(f.get("minutes")),
        attendees: String(f.get("attendees") || "").split(/[,;\s]+/).filter(Boolean), record: f.get("record") === "on" } });
      form.reset();
      reload();
    } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };

  if (!me.calendar_connected) return (
    <>
      <Band title="Calendar" sub="The notetaker joins the meetings in your calendar." />
      <div className="wrap">
        {me.calendar_lost && <p className="alert">Your calendar was disconnected, usually because of a changed password or a revoked permission. The notetaker won't join new meetings until you connect it again.</p>}
        <div className="panel">
          <h2>Connect your calendar</h2>
          <p className="muted">Sign in with Microsoft or Google so the notetaker can join your Teams, Meet and Zoom meetings automatically.</p>
          {sso && (sso.microsoft || sso.google ? (
            <div className="row">
              {sso.microsoft && <a className="btn primary" href="/auth/login/microsoft">Connect Microsoft 365</a>}
              {sso.google && <a className={`btn ${sso.microsoft ? "" : "primary"}`} href="/auth/login/google">Connect Google</a>}
            </div>
          ) : <p className="note">Calendar connection isn't set up yet: an administrator needs to add Microsoft or Google sign-in details.</p>)}
        </div>
      </div>
    </>
  );

  const days = new Map<string, Ev[]>();
  for (const e of data ?? []) days.set(fmtDay(e.start), [...(days.get(fmtDay(e.start)) ?? []), e]);
  return (
    <>
      <Band title="Calendar" sub="Choose which upcoming meetings the notetaker joins."
        actions={<button className="ghost" onClick={() => run(api("/api/calendar/sync", { method: "POST" }))}>Refresh from calendar</button>} />
      <div className="wrap">
      {(error || err) && <p className="error" role="alert">{error || err}</p>}
      {off && <p className="note">{recordOff(me, "meet") ? off : "Without the notetaker, only Google Meet meetings can be recorded: "
        + "someone in the call presses Record in Meet, or the organizer turns on auto-recording in the event."}</p>}
      {!data && !error && <Wait rows={4} />}
      {data?.length === 0 && <div className="empty"><h2>No upcoming meetings</h2><p>Meetings from your calendar appear here a week ahead.</p></div>}
      {[...days].map(([day, evs]) => (
        <section key={day} className="day">
          <h2>{day}</h2>
          {evs.map((e) => (
            <div key={e.id} className="mrow">
              <div className="mtime">{fmtTime(e.start)}</div>
              <div>
                <div className="mtitle">{e.meeting_id ? <A to={`/meetings/${e.meeting_id}`}>{e.title}</A> : e.title}</div>
                <div className="msum">{e.platform ? `${e.platform === "meet" ? "Google Meet" : e.platform === "teams" ? "Teams" : "Zoom"}, ${e.attendees} attendees` : "No online meeting link"}</div>
              </div>
              <div className="mmeta">
                {e.platform && (
                  <label className="check">
                    <input type="checkbox" checked={e.record} disabled={!!recordOff(me, e.platform)} aria-label={`Record ${e.title}`}
                      onChange={() => { setErr(null); run(api(`/api/calendar/${e.id}/record`, { body: { record: !e.record } }).then((r) => setErr(r.note))); }} />
                    Record
                  </label>
                )}
                {e.meeting_id && <span>One notetaker for everyone</span>}
              </div>
            </div>
          ))}
        </section>
      ))}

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
        <label className="check" style={{ marginTop: 14 }}><input type="checkbox" name="record" defaultChecked disabled={!!recordOff(me, me.meet_recordings ? "meet" : me.teams_recordings ? "teams" : null)} /> Send the notetaker</label>
        <button className="primary" disabled={busy} style={{ marginTop: 12 }}>{busy ? "Scheduling…" : "Schedule meeting"}</button>
      </form>
      </div>
    </>
  );
}
