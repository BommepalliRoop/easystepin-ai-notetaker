import { useEffect, useState, type ReactNode } from "react";
import { api, navigate, usePath, useApi } from "./api";
import Meetings from "./Meetings";
import MeetingView from "./MeetingView";
import { AskPage, CalendarPage, TasksPage } from "./Pages";
import Admin from "./Admin";

export type Me = {
  id: number; email: string; name: string; role: "admin" | "member";
  org: { name: string; domain: string }; calendar_connected: boolean; auto_join: string; consent_message: string;
};

export function Logo({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="7" fill="var(--brand)" />
      <rect x="7" y="17" width="4.5" height="8" rx="2" fill="#fff" />
      <rect x="13.75" y="12" width="4.5" height="13" rx="2" fill="#fff" />
      <rect x="20.5" y="7" width="4.5" height="18" rx="2" fill="var(--saffron)" />
    </svg>
  );
}

export function A({ to, children, ...rest }: { to: string; children: ReactNode; [k: string]: any }) {
  return (
    <a href={to} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); navigate(to); }} {...rest}>
      {children}
    </a>
  );
}

function Login() {
  const { data: p } = useApi<{ microsoft: boolean; google: boolean; dev: boolean }>("/auth/providers");
  const [email, setEmail] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const dev = async (e: React.FormEvent) => {
    e.preventDefault();
    try { await api("/auth/dev-login", { body: { email } }); location.href = "/"; }
    catch (x: any) { setErr(x.message); }
  };
  return (
    <div className="login">
      <div className="box">
        <Logo size={40} />
        <h1>EasyStepIn Notes</h1>
        <p className="muted">Accurate notes, decisions and action items from every meeting, with a link to exactly where each one was said.</p>
        <div className="sso">
          {p?.microsoft && <a className="btn primary" href="/auth/login/microsoft">Sign in with Microsoft</a>}
          {p?.google && <a className="btn" href="/auth/login/google">Sign in with Google</a>}
        </div>
        {p?.dev && (
          <form onSubmit={dev} style={{ marginTop: 24 }}>
            <label htmlFor="dev-email">Developer sign-in (disabled in production)</label>
            <div className="row" style={{ flexWrap: "nowrap" }}>
              <input id="dev-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@easystepin.com" />
              <button className="primary">Sign in</button>
            </div>
          </form>
        )}
        {p && !p.microsoft && !p.google && !p.dev && <p className="error">No sign-in method is configured. Ask your administrator to set up SSO.</p>}
        {err && <p className="error">{err}</p>}
      </div>
    </div>
  );
}

export default function App() {
  const path = usePath();
  const { data: me, loading, reload, setData } = useApi<Me>("/api/me");
  useEffect(() => {
    const out = () => setData(null);
    addEventListener("esn:signed-out", out);
    return () => removeEventListener("esn:signed-out", out);
  }, [setData]);

  if (loading && !me) return null;
  if (!me) return <Login />;

  const nav: [string, string][] = [["/", "Meetings"], ["/tasks", "My tasks"], ["/ask", "Ask"], ["/calendar", "Calendar"]];
  if (me.role === "admin") nav.push(["/admin", "Admin"]);
  const current = (to: string) => (to === "/" ? path === "/" || path.startsWith("/meetings") : path.startsWith(to));
  const mid = path.match(/^\/meetings\/(\d+)/)?.[1];

  let page: ReactNode;
  if (mid) page = <MeetingView id={Number(mid)} me={me} />;
  else if (path.startsWith("/tasks")) page = <TasksPage />;
  else if (path.startsWith("/ask")) page = <AskPage />;
  else if (path.startsWith("/calendar")) page = <CalendarPage me={me} />;
  else if (path.startsWith("/admin") && me.role === "admin") page = <Admin me={me} />;
  else page = <Meetings me={me} />;

  return (
    <>
      <a href="#main" className="sr-only">Skip to content</a>
      <header className="top">
        <div className="top-in">
          <A to="/" className="mark"><Logo /> <span>EasyStepIn <b>Notes</b></span></A>
          <nav className="nav" aria-label="Main">
            {nav.map(([to, label]) => <A key={to} to={to} aria-current={current(to) ? "page" : undefined}>{label}</A>)}
          </nav>
          <div className="who">
            <span>{me.name || me.email}</span>
            <button className="link" onClick={async () => { await api("/auth/logout", { method: "POST" }); reload(); }}>Sign out</button>
          </div>
        </div>
      </header>
      <main id="main">{page}</main>
    </>
  );
}
