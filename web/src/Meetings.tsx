import { useEffect, useRef, useState } from "react";
import { api, LANGS, fmtClock, fmtDate, fmtDay, fmtMinutes, fmtTime, isoDay, localNow, navigate, useApi } from "./api";
import { A, Band, notetakerOff, Wait, type Me } from "./App";
import { greeting, Overview, useAhead } from "./Home";
import { Answer, type QA } from "./Pages";
import { STEP } from "./Progress";
import { color } from "./Ribbon";

type Row = { id: number; title: string; started_at: string; duration_s: number; status: string; platform: string;
  summary: string; action_items: number; decisions: number; role: string; step: string | null; speakers: [string, string][] };
const PAGE = 50; // the API's default page

type Hit = { meeting_id: number; title: string; date: string; seg_from: number; text: string; // a passage, or the summary (seg_from -1)
  line: number; line_start: number; line_text: string }; // the passage's line with the words: where the result opens

const PLATFORM: Record<string, string> = { zoom: "Zoom", teams: "Teams", meet: "Google Meet", upload: "Upload" };
const STATUS: Record<string, string> = { ready: "Ready", processing: "Processing", queued: "Waiting", recording: "Recording",
  scheduled: "Scheduled", failed: "Failed" };

export function Status({ s, step }: { s: string; step?: string | null }) {
  return <span className={`pill ${s}`}>{(step && STEP[step]) || STATUS[s] || s}</span>;
}

export type Send = (files: File[], details: object) => void;

/** Why a file can't be sent, found out before sending hundreds of megabytes. */
const unfit = (f: File, me: Me) =>
  !f.size ? `${f.name} is empty.`
    : f.size > me.max_upload_mb * 2 ** 20 ? `${f.name} is larger than ${me.max_upload_mb} MB.`
      : f.type && !/^(audio|video)\/|ogg|octet-stream/.test(f.type) ? `${f.name} isn't an audio or video file.` : "";

function Upload({ me, send, close }: { me: Me; send: Send; close: () => void }) {
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState("");
  const err = files.map((f) => unfit(f, me)).filter(Boolean).join("\n");
  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const { file: _, ...details } = Object.fromEntries(new FormData(e.currentTarget));
    details.started_at = new Date(String(details.started_at)).toISOString(); // the picker has no time zone
    setBusy(true);
    try { // the server checks the details before it looks for the recording: a typo shows now, not after the whole upload
      await api("/api/meetings", { body: { ...details, upload: "0".repeat(32), size: 1 } });
    } catch (x: any) {
      if (x.status === 422) { setRefused(x.message); setBusy(false); return; }
    }
    send(files, details);
    close();
  };
  return (
    <form className="panel drawer" onSubmit={submit}>
      <h2>Upload a recording</h2>
      <div className="form-grid">
        <div>
          <label htmlFor="file">Audio or video files</label>
          <input id="file" name="file" type="file" accept="audio/*,video/*" multiple required onChange={(e) => setFiles([...e.target.files!])} />
          {files.length > 1 && <p className="small muted" style={{ margin: "4px 0 0" }}>{files.length} recordings, one meeting each. The details here apply to all of them.</p>}
        </div>
        <div>
          <label htmlFor="started_at">When the meeting took place</label>
          <input id="started_at" name="started_at" type="datetime-local" required defaultValue={localNow()} min="2000-01-01T00:00" max={`${isoDay(new Date())}T23:59`} />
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
      {(err || refused) && <p className="error" role="alert" style={{ whiteSpace: "pre-line" }}>{err || refused}</p>}
      <button className="primary" disabled={!!err || busy}>{busy ? "Checking…" : "Upload and create notes"}</button>
    </form>
  );
}

/** The searched words, marked in a result. */
const marked = (text: string, q: string) => {
  const words = q.trim().split(/\s+/).filter((w) => w.length > 2).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return words.length ? text.split(new RegExp(`(${words.join("|")})`, "gi")).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part)) : text;
};

function SendBot({ me, onDone }: { me: Me; onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const off = notetakerOff(me);
  if (off) return <p className="panel drawer muted">{off}</p>;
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

export default function Meetings({ me, send }: { me: Me; send: Send }) {
  const { data, error, reload } = useApi<Row[]>("/api/meetings");
  const [older, setOlder] = useState<Row[]>([]);
  const [more, setMore] = useState(true);
  const [drawer, setDrawer] = useState<"upload" | "bot" | null>(null);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [answer, setAnswer] = useState<QA | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ahead = useAhead(me);
  const ready = data?.filter((m) => m.status === "ready").length;
  const seen = useRef(ready);

  useEffect(() => { // a meeting that just finished can bring new tasks
    if (seen.current !== undefined && ready !== seen.current) ahead.reloadTasks();
    seen.current = ready;
  }, [ready, ahead.reloadTasks]);

  useEffect(() => { // refresh while anything is still being processed
    if (!data?.some((m) => ["queued", "processing", "recording"].includes(m.status))) return;
    const t = setInterval(reload, 5000);
    return () => clearInterval(t);
  }, [data, reload]);

  useEffect(() => {
    addEventListener("esn:uploaded", reload);
    return () => removeEventListener("esn:uploaded", reload);
  }, [reload]);

  const [looking, setLooking] = useState(false); // search or Ask, not "Show older"
  const run = async (f: () => Promise<unknown>, look = false) => {
    setBusy(true); setLooking(look); setErr(null);
    try { await f(); } catch (x: any) { setErr(x.message); } finally { setBusy(false); setLooking(false); }
  };
  const search = (e: React.FormEvent) => {
    e.preventDefault();
    setAnswer(null); setHits(null);
    if (q.trim()) run(async () => setHits(await api(`/api/search?q=${encodeURIComponent(q)}`)), true);
  };
  const ask = () => {
    if (q.trim().length < 2) return;
    setAnswer(null); setHits(null);
    run(async () => setAnswer(await api("/api/ask", { body: { question: q } })), true);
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
      <Band title={greeting(me)} tab="Meetings" sub={ahead.line || "Everything you attended or that was shared with you."}
        actions={<>
          <button className="ghost" onClick={() => setDrawer(drawer === "bot" ? null : "bot")} aria-expanded={drawer === "bot"}
            aria-keyshortcuts={drawer === "bot" ? "Escape" : undefined}>Send notetaker</button>
          <button className="lime" onClick={() => setDrawer(drawer === "upload" ? null : "upload")} aria-expanded={drawer === "upload"}
            aria-keyshortcuts={drawer === "upload" ? "Escape" : undefined}>Upload recording</button>
        </>}>
        <form className="ask-bar" onSubmit={search} role="search">
          <label htmlFor="q" className="sr-only">Search or ask about your meetings</label>
          <input id="q" aria-keyshortcuts="/" value={q} onChange={(e) => setQ(e.target.value)} placeholder="What did we decide about the release date?" />
          <button disabled={busy}>Search</button>
          <button type="button" className="primary" onClick={ask} disabled={busy}>Ask</button>
        </form>
      </Band>
      <div className="wrap">
        {drawer === "upload" && <Upload me={me} send={send} close={() => setDrawer(null)} />}
        {drawer === "bot" && <SendBot me={me} onDone={reload} />}
        {(err || error) && <p className="error" role="alert">{err || error}</p>}
        {looking && <p className="muted" role="status">Looking through your meetings…</p>}
        {(hits || answer) && <button className="link" onClick={() => { setHits(null); setAnswer(null); setQ(""); }}>Back to your meetings</button>}
        {answer && <Answer qa={answer} />}
        {hits && (
          <section className="day">
            <h2>{hits.length ? "Search results" : "No matches in meetings you can access"}</h2>
            {!hits.length && <p className="muted">Try fewer or different words, a person's name, or press Ask to put it as a question.</p>}
            {hits.map((h, i) => (
              <A key={i} to={`/meetings/${h.meeting_id}${h.seg_from >= 0 ? `#s${h.line}` : ""}`} className="mrow">
                <div className="mtime">{h.seg_from >= 0 ? fmtClock(h.line_start) : "Summary"}</div>
                <div><div className="mtitle">{h.title}</div><div className="msum">{marked(h.seg_from >= 0 ? h.line_text : h.text.replace(/^Summary of '.*?': /, ""), q)}</div></div>
                <div className="mmeta">{fmtDate(h.date)}</div>
              </A>
            ))}
          </section>
        )}

        {!hits && !answer && !looking && <Overview me={me} ahead={ahead} failed={data?.filter((m) => m.status === "failed" && m.role === "owner") ?? []} />}
        {!data && !error && <Wait rows={4} />}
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
                  {m.speakers.length > 0 && (
                    <div className="mwho">{m.speakers.map(([t, n]) => <span key={t}><span className="dot" style={{ background: color(t) }} />{n}</span>)}</div>
                  )}
                </div>
                <div className="mmeta">
                  {m.status === "ready"
                    ? <span className="counts"><b>{m.action_items}</b> {m.action_items === 1 ? "task" : "tasks"}, <b>{m.decisions}</b> {m.decisions === 1 ? "decision" : "decisions"}</span>
                    : <Status s={m.status} step={m.step} />}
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
