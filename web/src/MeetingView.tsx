import { useEffect, useRef, useState } from "react";
import { api, LANGS, fmtClock, fmtDate, fmtMinutes, fmtTime, navigate, useApi } from "./api";
import { A, type Me } from "./App";
import { Status } from "./Meetings";
import { Answer, type QA } from "./Pages";

type Item = { text: string; refs: number[]; confidence?: string };
type Action = { task: string; owner: string | null; due: string | null; due_text: string | null; refs: number[];
  confidence?: string; done?: boolean };
type Notes = { title: string; summary: string; key_points: Item[]; decisions: Item[]; action_items: Action[];
  open_questions: Item[]; language?: string };
type Seg = { id: number; speaker: string; start: number; end: number; text: string };
type Meeting = { id: number; title: string; started_at: string; duration_s: number; status: string; platform: string;
  role: "owner" | "editor" | "viewer"; notes: Notes | null; speaker_map: Record<string, string>; segments: Seg[];
  participants: { email: string; name: string }[]; access?: { email: string; role: string }[]; error: string | null;
  quality: { dropped: number; low_support: number } | null; escalated: boolean; has_audio: boolean;
  previous: { id: number; title: string; started_at: string; open: { task: string; owner: string; due: string | null }[] } | null;
  uninvited?: { name: string; suggest: string | null }[];
  transcript_purged: boolean; consent: { method: string; by?: string } | null };

const COLORS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)", "var(--s6)"];
const color = (tag: string) => COLORS[(parseInt(tag.replace(/\D/g, "") || "1") - 1) % COLORS.length];

export default function MeetingView({ id, me }: { id: number; me: Me }) {
  const { data: m, error, reload, setData } = useApi<Meeting>(`/api/meetings/${id}`);
  const [translated, setTranslated] = useState<Notes | null>(null);
  const [lang, setLang] = useState("");
  const [hit, setHit] = useState<number | null>(null);
  const [panel, setPanel] = useState<"share" | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement>(null);

  useEffect(() => {
    if (!m || ["ready", "failed"].includes(m.status)) return;
    const t = setInterval(reload, 4000);
    return () => clearInterval(t);
  }, [m, reload]);

  useEffect(() => { // deep link from search results: /meetings/12#s40
    const s = location.hash.match(/^#s(\d+)$/)?.[1];
    if (m?.segments.length && s) jump(Number(s));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [m?.segments.length]);

  if (error) return <p className="error">{error}</p>;
  if (!m) return null;

  const segById = new Map(m.segments.map((s) => [s.id, s]));
  const name = (tag: string | null) => (tag ? m.speaker_map[tag] || tag : "Unassigned");
  const canEdit = m.role !== "viewer";
  const notes = translated ?? m.notes;

  function jump(segId: number) {
    const el = document.getElementById(`s${segId}`);
    const box = el?.parentElement; // scroll the transcript panel only, not the page
    if (el && box) {
      box.scrollTo({ top: el.offsetTop - box.clientHeight / 3 });
      box.scrollIntoView({ block: "nearest" }); // stacked mobile layout: bring the panel into view
    }
    setHit(segId);
    setTimeout(() => setHit((h) => (h === segId ? null : h)), 2500);
    const s = segById.get(segId);
    if (s && audio.current) audio.current.currentTime = s.start;
  }

  const Refs = ({ refs }: { refs: number[] }) => (
    <>
      {refs.filter((r) => segById.has(r)).map((r) => (
        <button key={r} className="ref" onClick={() => jump(r)} aria-label={`Show where this was said, at ${fmtClock(segById.get(r)!.start)}`}>
          {fmtClock(segById.get(r)!.start)}
        </button>
      ))}
    </>
  );
  const Low = ({ c }: { c?: string }) => (c === "low" ? <span className="lowtag" title="The cited transcript only partly supports this. Check it.">check this</span> : null);

  const save = async (patch: Partial<Pick<Meeting, "title" | "speaker_map">> & { notes?: Notes }) => {
    await api(`/api/meetings/${m.id}`, { method: "PATCH", body: patch });
    setData({ ...m, ...patch } as Meeting);
  };
  const toggleDone = (i: number) => {
    if (!m.notes) return;
    const action_items = m.notes.action_items.map((a, j) => (j === i ? { ...a, done: !a.done } : a));
    save({ notes: { ...m.notes, action_items } });
  };
  const doTranslate = async (l: string) => {
    setLang(l);
    if (!l) { setTranslated(null); return; }
    setMsg("Translating…");
    try { setTranslated(await api(`/api/meetings/${m.id}/translate`, { body: { lang: l } })); setMsg(null); }
    catch (x: any) { setMsg(x.message); }
  };

  return (
    <>
      <div className="mhead">
        <div className="spread">
          <div style={{ flex: 1, minWidth: 260 }}>
            {canEdit ? (
              <h1><textarea className="title" rows={1} aria-label="Meeting title" defaultValue={m.title} maxLength={300}
                onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); } }}
                onBlur={(e) => e.target.value !== m.title && save({ title: e.target.value })} /></h1>
            ) : <h1>{m.title}</h1>}
            <div className="row muted small">
              <Status s={m.status} />
              <span>{fmtDate(m.started_at)}, {fmtTime(m.started_at)}</span>
              {m.duration_s > 0 && <span>{fmtMinutes(m.duration_s)}</span>}
              {m.participants.length > 0 && <span>{m.participants.length} participant{m.participants.length > 1 && "s"}</span>}
            </div>
          </div>
          <div className="row">
            {m.notes && (
              <select aria-label="Show notes in another language" value={lang} onChange={(e) => doTranslate(e.target.value)} style={{ width: "auto" }}>
                <option value="">Original language</option>
                {LANGS.map(([c, l]) => <option key={c} value={l}>{l}</option>)}
              </select>
            )}
            {m.notes && <a className="btn" href={`/api/meetings/${m.id}/export.docx`} download>Word</a>}
            {m.notes && <button onClick={() => window.print()}>Print or PDF</button>}
            {m.notes && <a className="btn" href={`/api/meetings/${m.id}/export.md`} download={`${m.title}.md`}>Text</a>}
            {m.role === "owner" && <button onClick={() => setPanel(panel ? null : "share")} aria-expanded={panel === "share"}>Share</button>}
            {m.role === "owner" && m.status === "recording" && (
              <button onClick={() => api(`/api/meetings/${m.id}/stop-bot`, { method: "POST" }).then(reload)}>Stop recording</button>
            )}
          </div>
        </div>
        {msg && <p className="note" style={{ marginTop: 10 }}>{msg}</p>}
        {panel === "share" && <Share m={m} me={me} onDone={() => { setPanel(null); reload(); }} />}
      </div>

      {m.status === "failed" && <p className="error">Processing failed: {m.error}. {m.role === "owner" && "Try “Process again” below."}</p>}
      {!["ready", "failed"].includes(m.status) && (
        <div className="panel" style={{ marginBottom: 20 }}>
          <h2>{m.status === "recording" ? "Recording in progress" : m.status === "scheduled" ? "Notetaker scheduled" : "Creating your notes"}</h2>
          <p className="muted">
            {m.status === "recording" ? "The notetaker is in the meeting. Notes are created automatically when it ends."
              : m.status === "scheduled" ? "The notetaker will join when the meeting starts."
              : "Transcribing and summarising. This page updates by itself when the notes are ready."}
          </p>
        </div>
      )}

      {m.uninvited && m.uninvited.length > 0 && panel !== "share" && (
        <div className="note row noprint" style={{ marginBottom: 16 }}>
          <span>{m.uninvited.map((u) => u.name).join(", ")} joined but {m.uninvited.length > 1 ? "don't match anyone" : "doesn't match anyone"} on the invite, so can't see these notes.</span>
          <button onClick={() => setPanel("share")}>Choose who to share with</button>
        </div>
      )}
      {m.previous && m.previous.open.length > 0 && (
        <div className="panel noprint" style={{ marginBottom: 20 }}>
          <h2>Still open from last time</h2>
          <ul>{m.previous.open.map((t, i) => (
            <li key={i}><b>{t.owner || "Unassigned"}</b> {t.task}{t.due && <span className="muted small">, due {fmtDate(t.due)}</span>}</li>
          ))}</ul>
          <A to={`/meetings/${m.previous.id}`}>Open the {fmtDate(m.previous.started_at)} meeting to tick these off</A>
        </div>
      )}

      {notes && (
        <div className="split">
          <div className="notes">
            <section>
              <h2>Summary</h2>
              <p className="summary">{notes.summary}</p>
              {m.quality && m.quality.dropped > 0 && (
                <p className="small muted">{m.quality.dropped} AI suggestion{m.quality.dropped > 1 ? "s were" : " was"} removed because nothing in the transcript supported {m.quality.dropped > 1 ? "them" : "it"}.</p>
              )}
            </section>
            <section>
              <h2>Action items</h2>
              {notes.action_items.length === 0 && <p className="muted">No action items were agreed.</p>}
              <ul>
                {notes.action_items.map((a, i) => (
                  <li key={i} className={`task ${a.done ? "done" : ""}`}>
                    <input type="checkbox" checked={!!a.done} disabled={!canEdit || !!translated} onChange={() => toggleDone(i)} aria-label={`Mark “${a.task}” done`} />
                    <div>
                      <span className="towner">{name(a.owner)}</span>{" "}
                      <span className={`ttext ${a.confidence === "low" ? "low" : ""}`}>{a.task}</span>
                      {(a.due || a.due_text) && <span className="muted small">, {a.due ? `due ${fmtDate(a.due)}` : `deadline as said: “${a.due_text}”`}</span>}
                      <Refs refs={a.refs} /><Low c={a.confidence} />
                    </div>
                  </li>
                ))}
              </ul>
            </section>
            {([["decisions", "Decisions", "No decisions were recorded."], ["key_points", "Key points", ""],
              ["open_questions", "Open questions", ""]] as const).map(([k, label, none]) =>
              (notes[k].length > 0 || none) && (
                <section key={k}>
                  <h2>{label}</h2>
                  {notes[k].length === 0 && <p className="muted">{none}</p>}
                  <ul>{notes[k].map((d, i) => (
                    <li key={i}><span className={d.confidence === "low" ? "low" : ""}>{d.text}</span><Refs refs={d.refs} /><Low c={d.confidence} /></li>
                  ))}</ul>
                </section>
              ))}
            <section>
              <h2>Ask about this meeting</h2>
              <AskMeeting id={m.id} onCite={jump} />
            </section>
            <section className="small muted">
              <p>Consent: {m.consent?.method === "bot_chat_announcement" ? "the notetaker announced the recording in the meeting chat" : `confirmed by ${m.consent?.by ?? "the uploader"} at upload`}.</p>
              {m.role === "owner" && (
                <div className="row">
                  <button onClick={() => api(`/api/meetings/${m.id}/reprocess`, { method: "POST" }).then(reload)} disabled={m.transcript_purged}>Process again</button>
                  <button className="danger" onClick={async () => {
                    if (!confirm("Delete this meeting, its recording, transcript and notes for everyone? This cannot be undone.")) return;
                    await api(`/api/meetings/${m.id}`, { method: "DELETE" });
                    navigate("/");
                  }}>Delete meeting</button>
                </div>
              )}
            </section>
          </div>

          <aside className="panel transcript" aria-label="Transcript">
            <header>
              <h2 style={{ margin: 0 }}>Transcript</h2>
              <div className="speakers">
                {[...new Set(m.segments.map((s) => s.speaker))].map((tag) => (
                  <span key={tag} className="chip">
                    <span className="dot" style={{ background: color(tag) }} />
                    {canEdit ? (
                      <input aria-label={`Name for speaker ${tag}`} defaultValue={m.speaker_map[tag] ?? ""} placeholder={`Speaker ${tag.slice(1)}`}
                        onBlur={(e) => e.target.value !== (m.speaker_map[tag] ?? "") && save({ speaker_map: { ...m.speaker_map, [tag]: e.target.value } })} />
                    ) : name(tag)}
                  </span>
                ))}
              </div>
              {m.has_audio && <audio ref={audio} controls preload="none" src={`/api/meetings/${m.id}/audio`} />}
            </header>
            <div className="tbody">
              {m.transcript_purged && <p className="muted">The transcript was deleted under your organisation's retention policy. The notes are kept.</p>}
              {m.segments.map((s) => (
                <div key={s.id} id={`s${s.id}`} className={`seg ${hit === s.id ? "hit" : ""}`}>
                  <span className="bar" style={{ background: color(s.speaker) }} />
                  <div>
                    <span className="who2" style={{ color: color(s.speaker) }}>{name(s.speaker)}</span>
                    <button className="when" onClick={() => audio.current && ((audio.current.currentTime = s.start), audio.current.play())}
                      aria-label={`Play from ${fmtClock(s.start)}`}>{fmtClock(s.start)}</button>
                    <div className="txt">{s.text}</div>
                  </div>
                </div>
              ))}
            </div>
          </aside>
        </div>
      )}
    </>
  );
}

function AskMeeting({ id, onCite }: { id: number; onCite: (seg: number) => void }) {
  const [q, setQ] = useState("");
  const [a, setA] = useState<QA | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const go = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try { setA(await api("/api/ask", { body: { question: q, meeting_id: id } })); }
    catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  return (
    <form className="qa" onSubmit={go}>
      <div className="row" style={{ flexWrap: "nowrap" }}>
        <label htmlFor="mq" className="sr-only">Question about this meeting</label>
        <input id="mq" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Who is following up with the vendor?" required minLength={2} />
        <button className="primary" disabled={busy}>{busy ? "Thinking…" : "Ask"}</button>
      </div>
      {err && <p className="error">{err}</p>}
      {a && <Answer qa={a} onCite={(c) => c.segment !== null && onCite(c.segment)} />}
    </form>
  );
}

function Share({ m, me, onDone }: { m: Meeting; me: Me; onDone: () => void }) {
  const [emails, setEmails] = useState((m.uninvited ?? []).map((u) => u.suggest).filter(Boolean).join(", "));
  const [role, setRole] = useState("viewer");
  const [err, setErr] = useState<string | null>(null);
  const go = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api(`/api/meetings/${m.id}/share`, { body: { emails: emails.split(/[,;\s]+/).filter(Boolean), role } });
      onDone();
    } catch (x: any) { setErr(x.message); }
  };
  return (
    <form className="panel drawer" onSubmit={go}>
      <h2>Share notes</h2>
      {m.uninvited && m.uninvited.length > 0 && (
        <p className="small muted">Joined without an invite: {m.uninvited.map((u) => u.name).join(", ")}. Names in a call aren't verified, so check each email before sharing.</p>
      )}
      <div className="row" style={{ alignItems: "stretch" }}>
        <label htmlFor="se" className="sr-only">Emails</label>
        <input id="se" value={emails} onChange={(e) => setEmails(e.target.value)} placeholder={`colleague@${me.org.domain}`} required style={{ flex: "1 1 220px", width: "auto" }} />
        <select aria-label="Access" value={role} onChange={(e) => setRole(e.target.value)} style={{ width: 130 }}>
          <option value="viewer">Can view</option><option value="editor">Can edit</option>
        </select>
        <button className="primary">Share and email notes</button>
      </div>
      {err && <p className="error">{err}</p>}
      {m.access && (
        <table style={{ marginTop: 14 }}>
          <tbody>{m.access.map((a) => (
            <tr key={a.email}><td>{a.email}</td><td>{a.role}</td>
              <td className="num">{a.role !== "owner" && (
                <button className="link danger" type="button" onClick={() => api(`/api/meetings/${m.id}/access/${encodeURIComponent(a.email)}`, { method: "DELETE" }).then(onDone)}>Remove</button>
              )}</td></tr>
          ))}</tbody>
        </table>
      )}
    </form>
  );
}
