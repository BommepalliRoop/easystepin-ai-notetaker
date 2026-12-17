import { Component, useEffect, useRef, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { api, navigate, usePath, useApi } from "./api";
import Meetings from "./Meetings";
import MeetingView from "./MeetingView";
import { AskPage, CalendarPage, TasksPage } from "./Pages";
import Admin from "./Admin";
import { useUploads } from "./Uploads";
import Ribbon, { color, type Seg } from "./Ribbon";

export type Me = {
  id: number; email: string; name: string; role: "admin" | "member";
  org: { name: string; domain: string }; calendar_connected: boolean; calendar_lost: boolean; auto_join: string; consent_message: string;
  max_upload_mb: number; notetaker_ready: boolean; meet_recordings: boolean; zoom_recordings: boolean; teams_recordings: boolean;
};
/** The meeting apps whose own recordings this person's meetings can get notes from, e.g. "Teams and Zoom". */
const ownRecordings = (me: Me) => [me.teams_recordings && "Teams", me.meet_recordings && "Google Meet", me.zoom_recordings && "Zoom"]
  .filter(Boolean).join(" and ");
/** Why the meeting notetaker can't be sent, or null when it can. */
export const notetakerOff = (me: Me) => me.auto_join === "off" ? "Your organisation has turned the meeting notetaker off."
  : !me.notetaker_ready ? "The meeting notetaker isn't set up yet: an administrator needs to add its key. Until then, upload a recording of the meeting."
    + (ownRecordings(me) ? ` ${ownRecordings(me)} meetings still get notes, from the meeting app's own recording, when someone records them.` : "")
  : null;
/** Why a calendar meeting can't be recorded, or null. Without the notetaker, Teams, Google Meet and Zoom record the call
 * themselves. */
export const recordOff = (me: Me, platform: string | null) =>
  ((platform === "teams" && me.teams_recordings) || (platform === "meet" && me.meet_recordings)
    || (platform === "zoom" && me.zoom_recordings)) && me.auto_join !== "off" ? null : notetakerOff(me);

const Logo = () => <img src="/brand/logo.png" alt="EasyStepIn" width={480} height={168} />;

export function A({ to, children, ...rest }: { to: string; children: ReactNode; [k: string]: any }) {
  return (
    <a href={to} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); navigate(to); }} {...rest}>
      {children}
    </a>
  );
}

/** Grey lines where content is about to appear. Shown only if loading takes a moment; no shimmer. */
export const Wait = ({ rows = 3 }: { rows?: number }) => (
  <div className="wait" role="status" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <span key={i} />)}</div>
);

/** Shortcuts are single keys, so they wait while you type in a field, hold Ctrl, Cmd or Alt, or read the shortcut list. */
export const ignore = (e: KeyboardEvent) => e.ctrlKey || e.metaKey || e.altKey || e.isComposing || e.defaultPrevented
  || !!document.querySelector("dialog[open]")
  || (e.key !== "Escape" && !!(e.target as Element).closest("input:not([type=checkbox]), textarea, select, [contenteditable]")); // a ticked task keeps focus

/** Why the last sign-in at Microsoft or Google didn't work: the server sends people back with a code, read once. */
const SIGNIN: Record<string, string> = {
  cancelled: "Sign-in was cancelled. Try again when you're ready.",
  expired: "That sign-in took too long or was started in another tab. Try again.",
  domain: "That account isn't from an organisation that uses EasyStepIn Notes. Sign in with your work account.",
  disabled: "Your account is turned off. Ask your administrator to turn it on again.",
  unverified: "That account has no verified email address, so it can't be used to sign in.",
  failed: "Sign-in didn't work. Try again in a minute, or tell your administrator.",
};
const signinNote: string | null = SIGNIN[new URLSearchParams(location.search).get("signin") ?? ""] ?? null;
if (signinNote) history.replaceState(null, "", location.pathname); // a reload must not say it again

const KEYS = [["/", "Search your meetings"], ["k", "Play or pause the recording"], ["← →", "Skip back or forward 5 seconds"],
  ["Esc", "Close the form you opened"], ["?", "Show these shortcuts"]];

const useTitle = (page: string) => useEffect(() => { document.title = `${page} | EasyStepIn Notes`; }, [page]);

/** The blue band at the top of every page. `tab` names the browser tab where the title isn't plain text or only greets. */
export function Band({ title, tab = String(title), sub, actions, children }: {
  title: ReactNode; tab?: string; sub?: ReactNode; actions?: ReactNode; children?: ReactNode;
}) {
  useTitle(tab);
  return (
    <div className="band">
      <div className="wrap">
        <div className="spread">
          <div className="band-title"><h1>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>
          {actions && <div className="row noprint">{actions}</div>}
        </div>
        {children}
      </div>
    </div>
  );
}

/** Without this, one unexpected error blanks the whole page. Happens mid-deploy, when an open tab is older than the server. */
class Catch extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError = () => ({ failed: true });
  render() {
    if (!this.state.failed) return this.props.children;
    return <Band title="This page didn't load properly" sub="Your meetings are safe. Reload to get the latest version."
      actions={<button className="lime" onClick={() => location.reload()}>Reload</button>} />;
  }
}

// The sign-in page shows the product working on a made-up meeting.
const SAMPLE: Seg[] = [
  [1, 0, 9, "Let's go through the mobile app release."], [2, 10, 24, "Onboarding is done, but payments still crash on older phones."],
  [3, 25, 34, "I'll fix the payment crash by Thursday."], [1, 35, 39, "Thanks, Daniel."], [2, 40, 47, "Do we still release on the 20th?"],
  [1, 48, 62, "Let's move the release to the 27th, so QA gets a full week."], [2, 63, 74, "Agreed. I'll tell the support team tomorrow."],
  [3, 75, 80, "Works for me."],
].map(([s, start, end, text], id) => ({ id, speaker: `S${s}`, start, end, text }) as Seg);
const NAMES: Record<string, string> = { S1: "Aman", S2: "Flo", S3: "Daniel" };

function Login({ note }: { note: string | null }) {
  const { data: p, error } = useApi<{ microsoft: boolean; google: boolean; dev: boolean }>("/auth/providers");
  useTitle("Sign in");
  const [email, setEmail] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [line, setLine] = useState(SAMPLE[5]);
  const dev = async (e: React.FormEvent) => {
    e.preventDefault();
    try { await api("/auth/dev-login", { body: { email } }); location.href = "/"; }
    catch (x: any) { setErr(x.message); }
  };
  return (
    <main className="login">
      <div className="box">
        <Logo />
        <h1>Meeting notes you can check</h1>
        <p className="muted">Sign in with your work account to see your meetings, decisions and tasks.</p>
        {note && <p className="error" role="alert">{note}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="sso">
          {p?.microsoft && <a className="btn primary" href="/auth/login/microsoft">Sign in with Microsoft</a>}
          {p?.google && <a className="btn" href="/auth/login/google">Sign in with Google</a>}
        </div>
        {p?.dev && (
          <form onSubmit={dev}>
            <label htmlFor="dev-email">Developer sign-in (disabled in production)</label>
            <div className="row nowrap">
              <input id="dev-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@easystepin.com" />
              <button className="primary">Sign in</button>
            </div>
          </form>
        )}
        {p && !p.microsoft && !p.google && !p.dev && <p className="error">No sign-in method is configured. Ask your administrator to set up SSO.</p>}
        {err && <p className="error">{err}</p>}
      </div>
      <div className="band show">
        <div>
          <h2>Every decision links to the moment it was said</h2>
          <div className="panel">
            <Ribbon segs={SAMPLE} duration={80} label={(t) => NAMES[t]} onJump={(id) => setLine(SAMPLE[id])}
              pins={[{ kind: "decision", seg: 5, text: "Move the release to the 27th" }, { kind: "task", seg: 2, text: "Daniel: fix the payment crash by Thursday" },
                { kind: "task", seg: 6, text: "Flo: tell the support team tomorrow" }]} />
            <p className="said" aria-live="polite"><span className="dot" style={{ background: color(line.speaker) }} /><b>{NAMES[line.speaker]}</b> {line.text}</p>
          </div>
          <p>An example meeting. Select a marker to see who said it.</p>
        </div>
      </div>
    </main>
  );
}

const NAV: [string, string, string][] = [ // path, label, icon
  ["/", "Meetings", "M4 10v4M8 6v12M12 9v6M16 4v16M20 10v4"],
  ["/tasks", "My tasks", "M4 12l5 5L20 6"],
  ["/ask", "Ask", "M4 5h16v11H9l-5 4z"],
  ["/calendar", "Calendar", "M4 6h16v14H4zM4 10h16M8 3v4M16 3v4"],
  ["/admin", "Admin", "M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4"],
];

export default function App() {
  const path = usePath();
  const { data: me, error, loading, reload, setData } = useApi<Me>("/api/me");
  const uploads = useUploads();
  const help = useRef<HTMLDialogElement>(null);
  const [note, setNote] = useState(signinNote); // signed in already: connecting a calendar is a sign-in too
  useEffect(() => {
    const out = () => setData(null);
    addEventListener("esn:signed-out", out);
    return () => removeEventListener("esn:signed-out", out);
  }, [setData]);
  useEffect(() => { // k and ← → are on the meeting page
    const on = (e: KeyboardEvent) => {
      if (!help.current || ignore(e)) return; // no list means signed out
      if (e.key === "Escape") { // press what says Esc is its shortcut: an open form's opener, or a task's Cancel
        const b = document.querySelector<HTMLElement>("[aria-keyshortcuts=Escape]");
        b?.click(); b?.focus();
      } else if (e.key === "?") {
        e.preventDefault();
        help.current.showModal();
      } else if (e.key === "/") {
        e.preventDefault(); // or the slash is typed into the box, and Firefox opens its own search
        if (!document.getElementById("q")) flushSync(() => navigate("/")); // draws the meeting list now
        document.getElementById("q")?.focus();
      }
    };
    addEventListener("keydown", on);
    return () => removeEventListener("keydown", on);
  }, []);

  if (loading && !me && !error) return null; // after an error the sign-in page stays, whatever is typed in it, while this tries again
  if (!me) return <Login note={note} />;

  const signOut = () => api("/auth/logout", { method: "POST" }).then(() => { setNote(null); return reload(); })
    .catch(() => setNote("Signing out didn't work, so you are still signed in. Check your connection and try again."));
  const current = (to: string) => (to === "/" ? path === "/" || path.startsWith("/meetings") : path.startsWith(to));
  const mid = path.match(/^\/meetings\/(\d+)/)?.[1];

  let page: ReactNode;
  if (mid) page = <MeetingView key={mid} id={Number(mid)} me={me} />;
  else if (path.startsWith("/tasks")) page = <TasksPage />;
  else if (path.startsWith("/ask")) page = <AskPage />;
  else if (path.startsWith("/calendar")) page = <CalendarPage me={me} />;
  else if (path.startsWith("/admin") && me.role === "admin") page = <Admin me={me} />;
  else if (path === "/" || path === "/meetings") page = <Meetings me={me} send={uploads.send} />;
  else page = <Band title="Page not found" sub={<A to="/">Back to your meetings</A>} />;

  return (
    <>
      <a href="#main" className="skip">Skip to content</a>
      <header className="top">
        <div className="wrap">
          <A to="/" className="mark"><Logo /><span>Notes</span></A>
          <nav aria-label="Main">
            {NAV.filter(([to]) => to !== "/admin" || me.role === "admin").map(([to, label, icon]) => (
              <A key={to} to={to} aria-current={current(to) ? "page" : undefined}>
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d={icon} /></svg>{label}
              </A>
            ))}
          </nav>
          <div className="who">
            <span title={me.name || me.email}>{me.name || me.email}</span>
            <button className="link" onClick={signOut}>Sign out</button>
          </div>
        </div>
      </header>
      {uploads.bar}
      {note && (
        <div className="wrap"><p className="error row" role="alert">{note}<button className="link" onClick={() => setNote(null)}>Dismiss</button></p></div>
      )}
      <main id="main"><Catch key={path}>{page}</Catch></main>
      <dialog ref={help} className="drawer" aria-labelledby="keys">
        <h2 id="keys">Keyboard shortcuts</h2>
        <table><tbody>{KEYS.map(([k, what]) => <tr key={k}><th scope="row"><kbd>{k}</kbd></th><td>{what}</td></tr>)}</tbody></table>
        <form method="dialog" className="row"><button className="primary">Close</button></form>
      </dialog>
    </>
  );
}
