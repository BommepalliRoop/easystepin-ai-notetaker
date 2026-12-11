import { useEffect, useState } from "react";
import { api, LANGS, fmtClock, fmtDate, fmtDay, fmtMinutes, fmtTime, isoDay, navigate, upload, useApi } from "./api";
import { A, Band, type Me } from "./App";
import { Answer, type QA } from "./Pages";

type Row = { id: number; title: string; started_at: string; duration_s: number; status: string; platform: string;
  summary: string; action_items: number; decisions: number; role: string };
const PAGE = 50; // the API's default page

type Hit = { meeting_id: number; title: string; date: string; seg_from: number; start: number; text: string };

const PLATFORM: Record<string, string> = { zoom: "Zoom", teams: "Teams", meet: "Google Meet", upload: "Upload" };
const STATUS: Record<string, string> = { ready: "Ready", processing: "Processing", queued: "Queued", recording: "Recording",
  scheduled: "Scheduled", failed: "Failed" };

export function Status({ s }: { s: string }) {
  return <span className={`pill ${s}`}>{STATUS[s] ?? s}</span>;
}

function Upload({ me, onDone, close }: { me: Me; onDone: () => void; close: () => void }) {
  const [sent, setSent] = useState<number | null>(null); // percent
  const [files, setFiles] = useState<File[]>([]);
  const [now, setNow] = useState(0); // the file being sent
  const [err, setErr] = useState<string | null>(null);
  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    form.set("started_at", new Date(String(form.get("started_at"))).toISOString()); // the picker has no time zone
    setErr(null);
    const failed: File[] = [], why: string[] = [];
    let id = 0;
    for (const [i, f] of files.entries()) { // one after another, so one bad file doesn't stop the rest
      setNow(i); setSent(0);
      form.set("file", f);
      try { id = (await upload("/api/meetings", form, setSent)).id; }
      catch (x: any) { failed.push(f); why.push(files.length > 1 ? `${f.name}: ${x.message}` : x.message); }
    }
    setSent(null);
    onDone();
    if (failed.length) { // pressing the button again sends only these
      setErr((files.length > 1 ? `${files.length - failed.length} of ${files.length} uploaded. These were not:\n` : "") + why.join("\n"));
      setFiles(failed);
    }
    else if (files.length === 1) navigate(`/meetings/${id}`);
    else close();
  };
  return (
    <form className="panel drawer" onSubmit={submit}>
      <h2>Upload a recording</h2>
      <div className="form-grid">
        <div>
          <label htmlFor="file">Audio or video files</label>
          <input id="file" name="file" type="file" accept="audio/*,video/*" multiple required onChange={(e) => { setFiles([...e.target.files!]); setErr(null); }} />
          {files.length > 1 && <p className="small muted" style={{ margin: "4px 0 0" }}>{files.length} recordings, one meeting each. The details here apply to all of them.</p>}
        </div>
        <div>
          <label htmlFor="started_at">When the meeting took place</label>
          <input id="started_at" name="started_at" type="datetime-local" required defaultValue={`${isoDay(new Date())}T${new Date().toTimeString().slice(0, 5)}`} />
          <p className="small muted" style={{ margin: "4px 0 0" }}>Deadlines such as “by Friday” are worked out from this date.</p>
        </div>
        {files.length < 2 && <div>
          <label htmlFor="title">Title (optional, we suggest one)</label>
          <input id="title" name="title" maxLength={300} />
        </div>}
        <div>
          <label htmlFor="participants">Participants' emails, comma separated</label>
          <input id="participants" name="participants" placeholder={`ravi@${me.org.domain}, anita@${me.org.domain}`} />
        </div>
        <div>
          <label htmlFor="language">Spoken language</label>
          <select id="language" name="language" defaultValue="">
            <option value="">Detect automatically (handles Hindi-English mix)</option>
            {LANGS.map(([c, l]) => <option key={c} value={c}>{l}</option>)}
          </select>
        </div>
      </div>
      <label className="check" style={{ marginTop: 16 }}>
        <input type="checkbox" name="consent" value="true" required />
        Everyone in this recording agreed to it being recorded, transcribed and summarised by AI.
      </label>
      <p className="small muted">Participants get read access and, if your organisation enables it, the notes by email.</p>
      {err && <p className="error" role="alert" style={{ whiteSpace: "pre-line" }}>{err}</p>}
      {sent !== null && <progress value={sent} max={100} aria-label="Upload progress" />}
      <button className="primary" disabled={sent !== null}>
        {sent === null ? "Upload and create notes" : `${files.length > 1 ? `${now + 1} of ${files.length}: ` : ""}${sent < 100 ? `Uploading, ${sent}%` : "Saving the recording…"}`}
      </button>
    </form>
  );
}

function SendBot({ me, onDone }: { me: Me; onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [err, setErr] = useState<string | null>(null);
  if (me.auto_join === "off") return <p className="panel drawer muted">Your organisation has turned the meeting notetaker off.</p>;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const r = await api("/api/meetings/bot", { body: { meeting_url: url } });
      onDone();
      navigate(`/meetings/${r.id}`);
    } catch (x: any) { setErr(x.message); }
  };
  return (
    <form className="panel drawer" onSubmit={submit}>
      <h2>Send the notetaker to a meeting</h2>
      <label htmlFor="url">Zoom, Microsoft Teams or Google Meet link</label>
      <div className="row nowrap">
        <input id="url" type="url" required value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://teams.microsoft.com/l/meetup-join/…" />
        <button className="primary">Send notetaker</button>
      </div>
      <p className="small muted" style={{ marginTop: 8 }}>On joining it posts this message in the meeting chat: “{me.consent_message}”</p>
      {err && <p className="error">{err}</p>}
    </form>
  );
}

export default function Meetings({ me }: { me: Me }) {
  const { data, error, reload } = useApi<Row[]>("/api/meetings");
  const [older, setOlder] = useState<Row[]>([]);
  const [more, setMore] = useState(true);
  const [drawer, setDrawer] = useState<"upload" | "bot" | null>(null);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [answer, setAnswer] = useState<QA | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => { // refresh while anything is still being processed
    if (!data?.some((m) => ["queued", "processing", "recording"].includes(m.status))) return;
    const t = setInterval(reload, 5000);
    return () => clearInterval(t);
  }, [data, reload]);

  const run = async (f: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await f(); } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  const search = (e: React.FormEvent) => {
    e.preventDefault();
    setAnswer(null); setHits(null);
    if (q.trim()) run(async () => setHits(await api(`/api/search?q=${encodeURIComponent(q)}`)));
  };
  const ask = () => {
    if (q.trim().length < 2) return;
    setAnswer(null); setHits(null);
    run(async () => setAnswer(await api("/api/ask", { body: { question: q } })));
  };
  const showOlder = () => run(async () => {
    const rows = await api<Row[]>(`/api/meetings?limit=${PAGE}&offset=${data!.length + older.length}`);
    setOlder([...older, ...rows]); setMore(rows.length === PAGE);
  });

  const days = new Map<string, Row[]>();
  const all = new Map([...older, ...(data ?? [])].map((m) => [m.id, m])); // a new meeting can shift one onto both pages
  for (const m of [...all.values()].sort((a, b) => b.started_at.localeCompare(a.started_at)))
    days.set(fmtDay(m.started_at), [...(days.get(fmtDay(m.started_at)) ?? []), m]);

  return (
    <>
      <Band title="Meetings" sub="Everything you attended or that was shared with you."
        actions={<>
          <button className="ghost" onClick={() => setDrawer(drawer === "bot" ? null : "bot")} aria-expanded={drawer === "bot"}>Send notetaker</button>
          <button className="lime" onClick={() => setDrawer(drawer === "upload" ? null : "upload")} aria-expanded={drawer === "upload"}>Upload recording</button>
        </>}>
        <form className="ask-bar" onSubmit={search} role="search">
          <label htmlFor="q" className="sr-only">Search or ask about your meetings</label>
          <input id="q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="What did we decide about the release date?" />
          <button disabled={busy}>Search</button>
          <button type="button" className="primary" onClick={ask} disabled={busy}>Ask</button>
        </form>
      </Band>
      <div className="wrap">
        {me.calendar_lost && (
          <p className="alert">The notetaker has lost access to your calendar, so it won't join new meetings. <A to="/calendar">Connect it again</A></p>
        )}
        {drawer === "upload" && <Upload me={me} onDone={reload} close={() => setDrawer(null)} />}
        {drawer === "bot" && <SendBot me={me} onDone={reload} />}
        {(err || error) && <p className="error" role="alert">{err || error}</p>}
        {busy && <p className="muted" role="status">Looking through your meetings…</p>}
        {answer && <Answer qa={answer} />}
        {hits && (
          <section className="day">
            <h2>{hits.length ? "Search results" : "No matches in meetings you can access"}</h2>
            {hits.map((h, i) => (
              <A key={i} to={`/meetings/${h.meeting_id}${h.seg_from >= 0 ? `#s${h.seg_from}` : ""}`} className="mrow">
                <div className="mtime">{h.seg_from >= 0 ? fmtClock(h.start) : "Summary"}</div>
                <div><div className="mtitle">{h.title}</div><div className="msum">{h.text}</div></div>
                <div className="mmeta">{fmtDate(h.date)}</div>
              </A>
            ))}
          </section>
        )}

        {data?.length === 0 && (
          <div className="empty">
            <h2>No meetings yet</h2>
            <p>Upload a recording or send the notetaker to your next call. Notes are usually ready a minute after the meeting ends.</p>
          </div>
        )}
        {[...days].map(([day, rows]) => (
          <section key={day} className="day">
            <h2>{day}</h2>
            {rows.map((m) => (
              <A key={m.id} to={`/meetings/${m.id}`} className="mrow">
                <div className="mtime">{fmtTime(m.started_at)}</div>
                <div>
                  <div className="mtitle">{m.title}</div>
                  <div className="msum">{m.summary || (["ready", "failed"].includes(m.status) ? "" : "Notes will appear here when processing finishes.")}</div>
                </div>
                <div className="mmeta">
                  {m.status === "ready"
                    ? <span className="counts"><b>{m.action_items}</b> {m.action_items === 1 ? "action" : "actions"}, <b>{m.decisions}</b> {m.decisions === 1 ? "decision" : "decisions"}</span>
                    : <Status s={m.status} />}
                  <span>{[PLATFORM[m.platform], fmtMinutes(m.duration_s)].filter(Boolean).join(", ")}</span>
                </div>
              </A>
            ))}
          </section>
        ))}
        {data && data.length >= PAGE && more && <button onClick={showOlder} disabled={busy}>Show older meetings</button>}
      </div>
    </>
  );
}
