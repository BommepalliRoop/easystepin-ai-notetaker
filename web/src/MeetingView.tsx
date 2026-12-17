import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { api, LANGS, fmtClock, fmtDate, fmtMinutes, fmtTime, navigate, useApi } from "./api";
import { A, Band, ignore, Wait, type Me } from "./App";
import { Status } from "./Meetings";
import { Answer, Due, type QA } from "./Pages";
import Player from "./Player";
import Progress, { type ProgressData } from "./Progress";
import Ribbon, { color, type Pin, type Seg } from "./Ribbon";

type Item = { text: string; refs: number[]; confidence?: string };
type Action = { task: string; owner: string | null; due: string | null; due_text: string | null; refs: number[];
  due_time?: string | null; confidence?: string; done?: boolean };
type Notes = { title: string; summary: string; key_points: Item[]; decisions: Item[]; action_items: Action[];
  open_questions: Item[]; language?: string };
type Meeting = { id: number; title: string; started_at: string; duration_s: number; status: string; platform: string;
  source: string; step: string | null; progress: ProgressData | null; ahead: number | null; now: string;
  role: "owner" | "editor" | "viewer"; notes: Notes | null; speaker_map: Record<string, string>; segments: Seg[];
  participants: { email: string; name: string }[]; access?: { email: string; role: string }[]; error: string | null;
  quality: { dropped: number; low_support: number } | null; escalated: boolean; has_audio: boolean; unclear: boolean;
  previous: { id: number; title: string; started_at: string; open: { task: string; owner: string; due: string | null; due_time: string | null }[] } | null;
  uninvited?: { name: string; suggest: string | null }[]; email_error?: string | null;
  my_tasks: number[]; transcript_purged: boolean; consent: { method: string; by?: string } | null };

/** A long title shows all its lines where the browser can't size a field to its text by itself (field-sizing).
 * ponytail: measured on load and while typing only, not when the window is resized. */
const grow = (t: HTMLTextAreaElement | null) => {
  if (!t || CSS.supports("field-sizing", "content")) return;
  t.style.height = "auto";
  t.style.height = `${t.scrollHeight + t.offsetHeight - t.clientHeight}px`;
};

export default function MeetingView({ id, me }: { id: number; me: Me }) {
  const { data: m, error, reload, setData } = useApi<Meeting>(`/api/meetings/${id}`);
  const [translated, setTranslated] = useState<Notes | null>(null);
  const [lines, setLines] = useState<Record<number, string> | null>(null); // transcript lines in the chosen language, by segment id
  const [lang, setLang] = useState("");
  const [hit, setHit] = useState<number | null>(null);
  const [panel, setPanel] = useState<"share" | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const playhead = useRef<HTMLDivElement>(null);
  const asked = useRef(""); // the language picked last: an answer for an earlier pick comes too late
  const [live, setLive] = useState<number | null>(null); // the line being played
  const [follow, setFollow] = useState(true);

  useEffect(() => { // keep the line being played in view, moving the transcript box only, and only when it's about to leave
    const el = live != null && follow ? document.getElementById(`s${live}`) : null;
    const box = el?.parentElement;
    if (!el || !box) return;
    const top = el.offsetTop - box.scrollTop;
    if (top < 0 || top + el.offsetHeight > box.clientHeight * 0.75) box.scrollTo({ top: el.offsetTop - box.clientHeight / 5 });
  }, [live, follow]);

  useEffect(() => { // k plays or pauses, ← → skip 5 seconds; App has the other shortcuts
    const on = (e: KeyboardEvent) => {
      const a = audio.current, skip = e.key === "ArrowLeft" ? -5 : e.key === "ArrowRight" ? 5 : 0;
      if (!a || ignore(e) || !(skip || e.key.toLowerCase() === "k")) return;
      e.preventDefault();
      if (skip) a.currentTime += skip;
      else if (a.paused) a.play(); else a.pause();
      setFollow(true);
    };
    addEventListener("keydown", on);
    return () => removeEventListener("keydown", on);
  }, []);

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

  if (!m) return error
    ? <Band title="This meeting can't be opened" sub={<>{error}. <A to="/">Back to your meetings</A></>} />
    : <><Band title="Opening the meeting…" /><div className="wrap"><Wait rows={6} /></div></>;

  const segById = new Map(m.segments.map((s) => [s.id, s]));
  const name = (tag: string | null) => (tag ? m.speaker_map[tag] || tag : "Unassigned");
  const canEdit = m.role !== "viewer";
  const notes = translated ?? m.notes;
  const inCall = m.status === "recording" && m.step !== "fetching"; // after the call, the recording is being fetched
  const noBot = m.consent?.method === "platform_recording_notice"; // the meeting app records it itself

  function jump(segId: number) {
    const el = document.getElementById(`s${segId}`);
    const box = el?.parentElement;
    if (el && box) {
      box.scrollTo({ top: el.offsetTop - box.clientHeight / 5, behavior: "instant" });
      el.scrollIntoView({ block: "nearest" }); // moves the page only if the line is still out of sight
    }
    setHit(segId);
    setFollow(true);
    setTimeout(() => setHit((h) => (h === segId ? null : h)), 2500);
    const s = segById.get(segId);
    if (s && audio.current) audio.current.currentTime = s.start;
  }

  const Refs = ({ refs }: { refs: number[] }) => (
    <>
      {" "}{refs.filter((r) => segById.has(r)).map((r) => (
        <button key={r} className="ref" onClick={() => jump(r)} aria-label={`Show where this was said, at ${fmtClock(segById.get(r)!.start)}`}>
          {fmtClock(segById.get(r)!.start)}
        </button>
      ))}
    </>
  );
  const Low = ({ c }: { c?: string }) => (c === "low" ? <span className="lowtag" title="The cited transcript only partly supports this. Check it.">check this</span> : null);

  const tell = (x: Error) => setMsg(x.message);
  const done = (text: string) => { setMsg(text); setTimeout(() => setMsg((x) => (x === text ? null : x)), 4000); }; // a confirmation fades; an error stays
  const save = (patch: Partial<Pick<Meeting, "title" | "speaker_map">>) =>
    api(`/api/meetings/${m.id}`, { method: "PATCH", body: patch }).then(() => {
      done("Saved."); // only the names sent: someone else may have named other speakers meanwhile
      setData((d) => d && { ...d, ...patch, speaker_map: { ...d.speaker_map, ...patch.speaker_map } });
    }).catch(tell);
  const saveTask = (i: number, change: Partial<Action>) =>
    api<Action>(`/api/meetings/${m.id}/action-items/${i}`, { method: "PATCH", body: { was: m.notes!.action_items[i].task, ...change } }).then((a) => {
      setMsg(null); setEditing(null);
      setData((d) => d && { ...d, notes: { ...d.notes!, action_items: d.notes!.action_items.map((x, j) => (j === i ? a : x)) } });
    }).catch(tell);
  const speakers = [...new Set(m.segments.map((s) => s.speaker))];
  const stop = () => { if (audio.current && !audio.current.paused) setFollow(false); }; // you scrolled away from the line being played
  const made = notes && ([[notes.action_items.length, "task"], [notes.decisions.length, "decision"], [notes.open_questions.length, "open question"]] as const)
    .filter(([n]) => n > 0).map(([n, w]) => `${n} ${w}${n > 1 ? "s" : ""}`).join(", ");
  const pins: Pin[] = [
    ...(notes?.decisions ?? []).map((d) => ({ kind: "decision" as const, seg: d.refs[0], text: d.text })),
    ...(notes?.action_items ?? []).map((a) => ({ kind: "task" as const, seg: a.refs[0], text: `${name(a.owner)}: ${a.task}` })),
  ];
  const original = () => { asked.current = ""; setLang(""); setTranslated(null); setLines(null); };
  const doTranslate = async (l: string) => {
    if (!l) { original(); setMsg(null); return; }
    asked.current = l; setLang(l); setMsg("Translating…"); setLines(null);
    const notesDone = api<Notes>(`/api/meetings/${m.id}/translate`, { body: { lang: l } })
      .then((t) => { if (asked.current === l) setTranslated(t); });
    const linesDone = (async () => { // a batch at a time, so a long meeting shows lines as they arrive
      let after = -1;
      while (m.segments.length && !m.transcript_purged) {
        const r = await api<{ lines: Record<number, string>; next: number | null }>(
          `/api/meetings/${m.id}/translate-transcript`, { body: { lang: l, after } });
        if (asked.current !== l) return;
        setLines((all) => ({ ...all, ...r.lines }));
        if (r.next === null) return;
        after = r.next;
      }
    })();
    try {
      await Promise.all([notesDone, linesDone]);
      if (asked.current === l) setMsg(null);
    } catch (x: any) {
      if (asked.current === l) { original(); tell(x); }
    }
  };

  const again = (language?: string) => { // a language = write the transcript again too
    const lose = [m.notes && "the notes, with any tasks you edited or ticked off", language !== undefined && m.segments.length > 0 && "the transcript and speaker names"].filter(Boolean);
    if (lose.length && !confirm(`This replaces ${lose.join(", and ")}. Continue?`)) return;
    api(`/api/meetings/${m.id}/reprocess`, { method: "POST", ...(language !== undefined && { body: { language } }) }).then(() => { original(); return reload(); }).catch(tell);
  };
  const manage = (
    <section className="small muted noprint">
      <p>Consent: {m.consent?.method === "bot_chat_announcement" ? "the notetaker announced the recording in the meeting chat"
        : m.consent?.method === "platform_recording_notice" ? "the meeting app told everyone in the call that it was recording"
        : `confirmed by ${m.consent?.by ?? "the uploader"} at upload`}.</p>
      {m.role === "owner" && m.has_audio && !m.transcript_purged && (
        <form className="row" style={{ marginBottom: 12 }} onSubmit={(e) => { e.preventDefault(); again(String(new FormData(e.currentTarget).get("language"))); }}>
          <label htmlFor="al" style={{ margin: 0 }}>Wrong language or speakers?</label>
          <select id="al" name="language" defaultValue=""><option value="">Detect language</option>{LANGS.map(([c, l]) => <option key={c} value={c}>{l}</option>)}</select>
          <button>Transcribe again</button>
        </form>
      )}
      {m.role === "owner" && (
        <div className="row">
          <button onClick={() => again()} disabled={m.transcript_purged}>Process again</button>
          <button className="danger" onClick={async () => {
            if (!confirm("Delete this meeting, its recording, transcript and notes for everyone? This cannot be undone.")) return;
            await api(`/api/meetings/${m.id}`, { method: "DELETE" }).then(() => navigate("/")).catch(tell);
          }}>Delete meeting</button>
        </div>
      )}
    </section>
  );
  const transcript = (
    <aside className="panel transcript" aria-label="Transcript">
      <header>
        <h2>Transcript</h2>
        {lines && <p className="small muted" role="status">Translated to {lang}. Hold the pointer over a line to see what was said.</p>}
        {m.has_audio && <Player src={`/api/meetings/${m.id}/audio`} duration={m.duration_s} audio={audio} onTime={(t) => {
          if (playhead.current) playhead.current.style.left = `${(t / Math.max(m.duration_s, 1)) * 100}%`;
          setLive(m.segments.findLast((s) => s.start <= t)?.id ?? null);
        }} />}
      </header>
      <div className="tbody" onWheel={stop} onTouchMove={stop} onPointerDown={(e) => e.target === e.currentTarget && stop()}
        onKeyDown={(e) => /^(Arrow(Up|Down)|Page(Up|Down)|Home|End)$/.test(e.key) && stop()}>
        {m.transcript_purged && <p className="muted">The transcript was deleted under your organisation's retention policy. The notes are kept.</p>}
        {m.segments.map((s) => (
          <div key={s.id} id={`s${s.id}`} className={`seg ${hit === s.id ? "hit" : live === s.id ? "now" : ""}`} aria-current={live === s.id || undefined}>
            <div>
              <span className="dot" style={{ background: color(s.speaker) }} />
              <span className="who2">{name(s.speaker)}</span>
              <button className="when" onClick={() => audio.current && ((audio.current.currentTime = s.start), audio.current.play(), setFollow(true))}
                aria-label={`Play from ${fmtClock(s.start)}`}>{fmtClock(s.start)}</button>
              <div className="txt" title={lines?.[s.id] ? `Original: ${s.text}` : undefined}>{lines?.[s.id] ?? s.text}</div>
            </div>
          </div>
        ))}
        {!follow && live != null && (
          <button className="back primary" onClick={() => setFollow(true)}>Back to the line being played</button>
        )}
      </div>
    </aside>
  );

  return (
    <>
      <img className="letterhead" src="/brand/logo.png" alt="EasyStepIn" />
      <Band
        tab={m.title}
        title={canEdit
          ? <textarea key={m.title} className="title" rows={1} aria-label="Meeting title" defaultValue={m.title} maxLength={300}
              ref={grow} onInput={(e) => grow(e.currentTarget)} // key: the notes' title arrives while the page is open
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); } }}
              onBlur={(e) => {
                const title = e.target.value.trim();
                if (!title) { e.target.value = m.title; grow(e.target); } // a meeting keeps its title
                else if (title !== m.title) save({ title });
              }} />
          : m.title}
        sub={<>
          {m.status !== "ready" && <Status s={m.status} step={m.step} />}
          <span>{fmtDate(m.started_at)}, {fmtTime(m.started_at)}</span>
          {m.duration_s > 0 && <span>{fmtMinutes(m.duration_s)}</span>}
          {m.participants.length > 0 && <span>{m.participants.length} participant{m.participants.length > 1 && "s"}</span>}
          {made && <span>{made}</span>}
        </>}
        actions={<>
          {m.notes && (
            <select aria-label="Show notes and transcript in another language" value={lang} onChange={(e) => doTranslate(e.target.value)}>
              <option value="">Original language</option>
              {LANGS.map(([c, l]) => <option key={c} value={l}>{l}</option>)}
            </select>
          )}
          {m.notes && <a className="btn ghost" href={`/api/meetings/${m.id}/export.docx`} download>Word</a>}
          {m.notes && <button className="ghost" onClick={() => window.print()}>Print or PDF</button>}
          {m.notes && <a className="btn ghost" href={`/api/meetings/${m.id}/export.md`} download={`${m.title}.md`}>Text</a>}
          {m.role === "owner" && inCall && !noBot && (
            <button className="ghost" onClick={() => api(`/api/meetings/${m.id}/stop-bot`, { method: "POST" }).then(reload).catch(tell)}>Stop recording</button>
          )}
          {m.role === "owner" && <button className="lime" onClick={() => setPanel(panel ? null : "share")} aria-expanded={panel === "share"}
            aria-keyshortcuts={panel === "share" ? "Escape" : undefined}>Share</button>}
        </>} />
      <div className={`wrap ${notes && m.segments.length ? "lift" : ""}`}>
      {notes && m.segments.length > 0 && (
        <div className="panel noprint">
          <Ribbon segs={m.segments} duration={m.duration_s} pins={pins} onJump={jump} playhead={m.has_audio ? playhead : undefined} label={(tag) => (canEdit
            ? <input key={m.speaker_map[tag]} aria-label={`Name for speaker ${tag.slice(1)}`} defaultValue={m.speaker_map[tag] ?? ""} placeholder={`Speaker ${tag.slice(1)}`}
                maxLength={100} onBlur={(e) => e.target.value !== (m.speaker_map[tag] ?? "") && save({ speaker_map: { [tag]: e.target.value } })} />
            : <span className="clip" title={name(tag)}>{name(tag)}</span>)} />
        </div>
      )}
      {msg && <p className="note stay" role="status">{msg}</p>}
      {panel === "share" && <Share m={m} me={me} onDone={(text) => { setPanel(null); reload(); done(text); }} onChange={reload} />}

      {m.status === "failed" && (<>
        {!notes && !!m.progress?.steps.length && <div className="panel"><h2>Creating your notes</h2><Progress m={m} /></div>}
        <p className="error">{m.error}</p>
        {!notes && <div className="split"><div className="notes">{manage}</div>{m.segments.length > 0 && transcript}</div>}
      </>)}
      {!["ready", "failed"].includes(m.status) && (
        <div className="panel">
          <h2>{inCall ? "Recording in progress" : m.status === "scheduled" ? (noBot ? "Waiting for the meeting" : "Notetaker scheduled") : "Creating your notes"}</h2>
          <Progress m={m} />
          <p className="muted">
            {noBot && (inCall || m.status === "scheduled") ? "Someone in the call must press Record in the meeting app, unless the organiser turned on "
                + "auto-recording. Notes are created once the app has saved the recording."
              : inCall ? "The notetaker is in the meeting. Notes are created automatically when it ends."
              : m.status === "scheduled" ? "The notetaker will join when the meeting starts."
              : "You can leave this page. The meeting list shows when it's done."}
          </p>
        </div>
      )}

      {m.uninvited && m.uninvited.length > 0 && panel !== "share" && (
        <div className="note row noprint">
          <span>{m.uninvited.map((u) => u.name).join(", ")} joined but {m.uninvited.length > 1 ? "don't match anyone" : "doesn't match anyone"} on the invite, so can't see these notes.</span>
          <button onClick={() => setPanel("share")}>Choose who to share with</button>
        </div>
      )}
      {m.email_error && panel !== "share" && (
        <div className="alert row noprint" role="status">
          <span>{m.email_error}</span>
          <button onClick={() => setPanel("share")}>Share</button>
        </div>
      )}
      {m.previous && m.previous.open.length > 0 && (
        <div className="carry noprint">
          <h2>Still open from last time</h2>
          <ul>{m.previous.open.map((t, i) => (
            <li key={i}>{t.task} <span className="tmeta"><b>{t.owner || "Unassigned"}</b>{t.due && <Due due={t.due} time={t.due_time} />}</span></li>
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
              {m.unclear && <p className="note">Parts of this recording were hard to hear. Check names, numbers and dates against the audio before relying on them.</p>}
              {m.quality && m.quality.dropped > 0 && (
                <p className="small muted">{m.quality.dropped} AI suggestion{m.quality.dropped > 1 ? "s were" : " was"} removed because nothing in the transcript supported {m.quality.dropped > 1 ? "them" : "it"}.</p>
              )}
            </section>
            <section>
              <h2>Tasks</h2>
              {notes.action_items.length === 0 && <p className="muted">No tasks were agreed.</p>}
              <ul className="tasks">
                {notes.action_items.map((a, i) => (editing === i && !translated ? (
                  <TaskEdit key={i} a={a} speakers={speakers} name={name} onSave={(c) => saveTask(i, c)} onCancel={() => { flushSync(() => setEditing(null)); document.getElementById(`edit${i}`)?.focus(); }} />
                ) : (
                  <li key={i} className={`task ${a.done ? "done" : ""}`}>
                    <input type="checkbox" checked={!!(m.notes?.action_items[i] ?? a).done} disabled={!(canEdit || m.my_tasks.includes(i)) || !!translated} onChange={() => saveTask(i, { done: !a.done })} aria-label={`Mark “${a.task}” done`} />
                    <div>
                      <div><span className={`ttext ${a.confidence === "low" ? "low" : ""}`}>{a.task}</span><Refs refs={a.refs} /><Low c={a.confidence} /></div>
                      <div className="tmeta">
                        <span>{a.owner && speakers.includes(a.owner) && <span className="dot" style={{ background: color(a.owner) }} />}<b>{name(a.owner)}</b></span>
                        {a.due ? <Due due={a.due} time={(m.notes?.action_items[i] ?? a).due_time} done={a.done} /> : a.due_text && <span>Deadline as said: “{a.due_text}”</span>}
                        {canEdit && !translated && <button id={`edit${i}`} className="link noprint" onClick={() => setEditing(i)} aria-label={`Edit “${a.task}”`}>Edit</button>}
                      </div>
                    </div>
                  </li>
                )))}
              </ul>
            </section>
            {([["decisions", "Decisions", "No decisions were recorded."], ["key_points", "Key points", ""],
              ["open_questions", "Open questions", ""]] as const).map(([k, label, none]) =>
              (notes[k].length > 0 || none) && (
                <section key={k}>
                  <h2>{label}</h2>
                  {notes[k].length === 0 && <p className="muted">{none}</p>}
                  <ul className={k}>{notes[k].map((d, i) => (
                    <li key={i}><span className={d.confidence === "low" ? "low" : ""}>{d.text}</span><Refs refs={d.refs} /><Low c={d.confidence} /></li>
                  ))}</ul>
                </section>
              ))}
            <section>
              <h2>Ask about this meeting</h2>
              <AskMeeting id={m.id} onCite={jump} />
            </section>
            {manage}
          </div>

          {transcript}
        </div>
      )}
      </div>
    </>
  );
}

function TaskEdit({ a, speakers, name, onSave, onCancel }: { a: Action; speakers: string[]; name: (t: string | null) => string;
  onSave: (c: Partial<Action>) => void; onCancel: () => void }) {
  const submit = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget), who = String(f.get("owner")).trim(), due = String(f.get("due")) || null;
    onSave({ task: String(f.get("task")).trim(), owner: speakers.find((t) => name(t) === who) ?? (who || null),
      ...(due !== a.due && { due }) }); // leave "deadline as said" alone unless a date was picked
  };
  return (
    <li>
      <form className="panel edit" onSubmit={submit} onKeyDown={(e) => {
        if (e.key === "Escape" && !e.nativeEvent.isComposing) { e.preventDefault(); onCancel(); } // so an open Share form stays open
      }}>
        <label htmlFor="et">Task</label>
        <textarea id="et" name="task" defaultValue={a.task} required maxLength={1000} rows={2} autoFocus />
        <div className="form-grid">
          <div><label htmlFor="eo">Owner</label>
            <input id="eo" name="owner" defaultValue={a.owner ? name(a.owner) : ""} list="owners" placeholder="Unassigned" maxLength={100} />
            <datalist id="owners">{speakers.map((t) => <option key={t} value={name(t)} />)}</datalist></div>
          <div><label htmlFor="ed">Due</label><input id="ed" name="due" type="date" min="2000-01-01" defaultValue={a.due ?? ""} /></div>
        </div>
        <div className="row"><button className="primary">Save task</button><button type="button" onClick={onCancel} aria-keyshortcuts="Escape">Cancel</button></div>
      </form>
    </li>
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
      <div className="row nowrap">
        <label htmlFor="mq" className="sr-only">Question about this meeting</label>
        <input id="mq" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Who is following up with the vendor?" required minLength={2} />
        <button className="primary" disabled={busy}>{busy ? "Thinking…" : "Ask"}</button>
      </div>
      {err && <p className="error">{err}</p>}
      {a && <Answer qa={a} onCite={(c) => c.segment !== null && onCite(c.segment)} />}
    </form>
  );
}

function Share({ m, me, onDone, onChange }: { m: Meeting; me: Me; onDone: (text: string) => void; onChange: () => void }) {
  const [emails, setEmails] = useState((m.uninvited ?? []).map((u) => u.suggest).filter(Boolean).join(", "));
  const [role, setRole] = useState("viewer");
  const [err, setErr] = useState<string | null>(null);
  const go = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const list = emails.split(/[,;\s]+/).filter(Boolean);
      await api(`/api/meetings/${m.id}/share`, { body: { emails: list, role } });
      onDone(`Shared with ${list.length === 1 ? list[0] : `${list.length} people`}.${m.status === "ready" ? "" : " They can open the notes once they're ready."}`);
    } catch (x: any) { setErr(x.message); }
  };
  return (
    <form className="panel drawer" onSubmit={go}>
      <h2>Share notes</h2>
      {m.uninvited && m.uninvited.length > 0 && (
        <p className="small muted">Joined without an invite: {m.uninvited.map((u) => u.name).join(", ")}. Names in a call aren't verified, so check each email before sharing.</p>
      )}
      <div className="row">
        <label htmlFor="se" className="sr-only">Emails</label>
        <input id="se" value={emails} onChange={(e) => setEmails(e.target.value)} placeholder={`colleague@${me.org.domain}`} required className="grow" />
        <select aria-label="Access" value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="viewer">Can view</option><option value="editor">Can edit</option>
        </select>
        <button className="primary">{m.status === "ready" ? "Share and email notes" : "Share"}</button>
      </div>
      {err && <p className="error">{err}</p>}
      {m.access && (
        <table>
          <tbody>{m.access.map((a) => (
            <tr key={a.email}><td>{a.email}</td><td>{a.role}</td>
              <td className="num">{a.role !== "owner" && (
                <button className="link danger" type="button" onClick={() => api(`/api/meetings/${m.id}/access/${encodeURIComponent(a.email)}`, { method: "DELETE" }).then(onChange).catch((x) => setErr(x.message))} aria-label={`Remove ${a.email}`}>Remove</button>
              )}</td></tr>
          ))}</tbody>
        </table>
      )}
    </form>
  );
}
