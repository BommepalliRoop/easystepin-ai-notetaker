import { useEffect, useState } from "react";
import { api, fmtClock, fmtDate, fmtMinutes, fmtTime, navigate, useApi } from "./api";
import { A, type Me } from "./App";
import { Answer, type QA } from "./Pages";

type Row = { id: number; title: string; started_at: string; duration_s: number; status: string; platform: string;
  summary: string; action_items: number; decisions: number; role: string };
type Hit = { meeting_id: number; title: string; date: string; seg_from: number; start: number; text: string };

const PLATFORM: Record<string, string> = { zoom: "Zoom", teams: "Teams", meet: "Google Meet", upload: "Upload" };
const STATUS: Record<string, string> = { ready: "Ready", processing: "Processing", queued: "Queued", recording: "Recording",
  scheduled: "Scheduled", failed: "Failed" };

export function Status({ s }: { s: string }) {
  return <span className={`pill ${s}`}>{STATUS[s] ?? s}</span>;
}

function Upload({ me, onDone }: { me: Me; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api("/api/meetings", { form: new FormData(e.currentTarget) });
      onDone();
      navigate(`/meetings/${r.id}`);
    } catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <form className="panel drawer" onSubmit={submit}>
      <h2>Upload a recording</h2>
      <div className="form-grid">
        <div>
          <label htmlFor="file">Audio or video file</label>
          <input id="file" name="file" type="file" accept="audio/*,video/*" required />
        </div>
        <div>
          <label htmlFor="title">Title (optional, we suggest one)</label>
          <input id="title" name="title" maxLength={300} />
        </div>
        <div>
          <label htmlFor="participants">Participants' emails, comma separated</label>
          <input id="participants" name="participants" placeholder={`ravi@${me.org.domain}, anita@${me.org.domain}`} />
        </div>
        <div>
          <label htmlFor="language">Spoken language</label>
          <select id="language" name="language" defaultValue="">
            <option value="">Detect automatically (handles Hindi-English mix)</option>
            <option value="en">English</option><option value="hi">Hindi</option><option value="ta">Tamil</option>
            <option value="te">Telugu</option><option value="kn">Kannada</option><option value="mr">Marathi</option>
          </select>
        </div>
      </div>
      <label className="check" style={{ marginTop: 16 }}>
        <input type="checkbox" name="consent" value="true" required />
        Everyone in this recording agreed to it being recorded, transcribed and summarised by AI.
      </label>
      <p className="small muted">Participants get read access and, if your organisation enables it, the notes by email.</p>
      {err && <p className="error">{err}</p>}
      <button className="primary" disabled={busy}>{busy ? "Uploading…" : "Upload and create notes"}</button>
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
      <div className="row" style={{ flexWrap: "nowrap" }}>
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
  const [drawer, setDrawer] = useState<"upload" | "bot" | null>(null);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [answer, setAnswer] = useState<QA | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { // refresh while anything is still being processed
    if (!data?.some((m) => ["queued", "processing", "recording"].includes(m.status))) return;
    const t = setInterval(reload, 5000);
    return () => clearInterval(t);
  }, [data, reload]);

  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!q.trim()) { setHits(null); return; }
    setAnswer(null);
    setHits(await api(`/api/search?q=${encodeURIComponent(q)}`));
  };
  const ask = async () => {
    if (!q.trim()) return;
    setBusy(true); setHits(null);
    try { setAnswer(await api("/api/ask", { body: { question: q } })); } finally { setBusy(false); }
  };

  return (
    <>
      <div className="spread">
        <div>
          <h1>Meetings</h1>
          <p className="muted">Everything you attended or that was shared with you.</p>
        </div>
        <div className="row">
          <button onClick={() => setDrawer(drawer === "bot" ? null : "bot")} aria-expanded={drawer === "bot"}>Send notetaker</button>
          <button className="primary" onClick={() => setDrawer(drawer === "upload" ? null : "upload")} aria-expanded={drawer === "upload"}>Upload recording</button>
        </div>
      </div>
      {drawer === "upload" && <Upload me={me} onDone={reload} />}
      {drawer === "bot" && <SendBot me={me} onDone={reload} />}

      <form className="ask-bar" onSubmit={search} role="search">
        <label htmlFor="q" className="sr-only">Search or ask about your meetings</label>
        <input id="q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search meetings, or ask: what did we decide about the release date?" />
        <button>Search</button>
        <button type="button" className="primary" onClick={ask} disabled={busy}>{busy ? "Thinking…" : "Ask"}</button>
      </form>
      {answer && <Answer qa={answer} />}
      {hits && (
        <div className="list" style={{ marginBottom: 20 }}>
          {hits.length === 0 && <div className="empty">No matches in meetings you can access.</div>}
          {hits.map((h, i) => (
            <A key={i} to={`/meetings/${h.meeting_id}${h.seg_from >= 0 ? `#s${h.seg_from}` : ""}`} className="mrow">
              <div className="mdate"><strong>{fmtDate(h.date)}</strong>{h.seg_from >= 0 ? fmtClock(h.start) : "Summary"}</div>
              <div><div className="mtitle">{h.title}</div><div className="msum">{h.text}</div></div>
              <div />
            </A>
          ))}
        </div>
      )}

      {error && <p className="error">{error}</p>}
      <div className="list">
        {data?.length === 0 && (
          <div className="empty">
            <h2>No meetings yet</h2>
            <p>Upload a recording or send the notetaker to your next call. Notes are usually ready a minute after the meeting ends.</p>
          </div>
        )}
        {data?.map((m) => (
          <A key={m.id} to={`/meetings/${m.id}`} className="mrow">
            <div className="mdate"><strong>{fmtDate(m.started_at)}</strong>{fmtTime(m.started_at)}</div>
            <div>
              <div className="mtitle">{m.title}</div>
              <div className="msum">{m.summary || (m.status === "ready" ? "" : "Notes will appear here when processing finishes.")}</div>
            </div>
            <div className="mmeta">
              <Status s={m.status} />
              <span>{[PLATFORM[m.platform], fmtMinutes(m.duration_s)].filter(Boolean).join(", ")}</span>
              {m.status === "ready" && <span>{m.action_items} actions, {m.decisions} decisions</span>}
            </div>
          </A>
        ))}
      </div>
    </>
  );
}
