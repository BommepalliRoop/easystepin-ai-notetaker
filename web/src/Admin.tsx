import { useState } from "react";
import { api, LANGS, fmtDate, fmtTime, useApi } from "./api";
import { Band, Wait, type Me } from "./App";

type Usage = { days: number; total_cost_usd: number; meeting_hours: number; cost_per_meeting_hour: number | null;
  meetings: Record<string, number>; success_rate: number | null;
  by_model: { task: string; provider: string; model: string; calls: number; input_tokens: number; cache_read_tokens: number;
    cache_write_tokens: number; output_tokens: number; audio_minutes: number; cost_usd: number; avg_latency_ms: number;
    local_cache_hits: number }[];
  daily: { day: string; cost_usd: number }[] };
type Policy = { auto_join: string; consent_message: string; audio_retention_days: number; transcript_retention_days: number;
  auto_share: string; share_external: boolean; redact_pii: boolean; processing_mode: string; summary_language: string; terms: string[] };
type U = { id: number; email: string; name: string; role: string; active: boolean; last_login: string | null };
type Audit = { at: string; user: string | null; action: string; target: string; detail: Record<string, unknown>; ip: string | null };

const usd = (v: number | null | undefined, d = 2) => (v == null ? "–" : `$${v.toFixed(v > 0 && v < 1 ? Math.max(d, 4) : d)}`);
const num = (v: number) => v.toLocaleString();

export default function Admin({ me }: { me: Me }) {
  const [tab, setTab] = useState<"usage" | "policy" | "users" | "audit">("usage");
  return (
    <>
      <Band title="Admin" sub={`Policy and people for ${me.org.name}. Admins can't read meetings they weren't invited to.`} />
      <div className="wrap">
      <div className="tabs" role="tablist">
        {(["usage", "policy", "users", "audit"] as const).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>
            {{ usage: "Usage and cost", policy: "Policy", users: "People", audit: "Audit log" }[t]}
          </button>
        ))}
      </div>
      {tab === "usage" && <UsageTab />}
      {tab === "policy" && <PolicyTab />}
      {tab === "users" && <UsersTab me={me} />}
      {tab === "audit" && <AuditTab />}
      </div>
    </>
  );
}

function UsageTab() {
  const [days, setDays] = useState(30);
  const [at, setAt] = useState<number | null>(null); // the day under the pointer
  const { data: u, error } = useApi<Usage>(`/api/admin/usage?days=${days}`);
  if (error) return <p className="error">{error}</p>;
  if (!u) return <Wait rows={4} />;
  const max = Math.max(...u.daily.map((d) => d.cost_usd), 0.0001);
  const peak = u.daily.find((d) => d.cost_usd === max); // none when nothing was spent
  const llm = u.by_model.filter((r) => r.audio_minutes === 0);
  const inTok = llm.reduce((s, r) => s + r.input_tokens + r.cache_read_tokens + r.cache_write_tokens, 0);
  const cached = llm.reduce((s, r) => s + r.cache_read_tokens, 0);
  return (
    <>
      <div className="row" style={{ marginBottom: 14 }}>
        <label htmlFor="days" style={{ margin: 0 }}>Period</label>
        <select id="days" value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ width: "auto" }}>
          <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
        </select>
      </div>
      <div className="kpis">
        <div className="kpi"><div className="v">{usd(u.total_cost_usd)}</div><div className="l">AI cost</div></div>
        <div className="kpi"><div className="v">{u.meeting_hours >= 1 ? `${u.meeting_hours.toFixed(1)} h` : `${Math.round(u.meeting_hours * 60)} min`}</div><div className="l">Meetings processed</div></div>
        <div className="kpi"><div className="v">{usd(u.cost_per_meeting_hour, 3)}</div><div className="l">Cost per meeting hour</div></div>
        <div className="kpi"><div className="v">{u.success_rate == null ? "–" : `${(u.success_rate * 100).toFixed(1)}%`}</div><div className="l">Processed without failure</div></div>
        <div className="kpi"><div className="v">{inTok ? `${Math.round((cached / inTok) * 100)}%` : "–"}</div><div className="l">AI input reused from cache, billed at a fraction</div></div>
      </div>
      <div className="panel">
        <h2>Daily cost{peak && <span className="muted small" aria-live="polite">
          {at != null && u.daily[at] ? `${fmtDate(u.daily[at].day)}: ${usd(u.daily[at].cost_usd, 4)}` : `highest ${usd(max)}, on ${fmtDate(peak.day)}`}
        </span>}</h2>
        {!peak ? <p className="muted">No AI usage in this period.</p> : (
          <div className="chart" onMouseLeave={() => setAt(null)}>
            <div className="bars" role="img" aria-label={`Daily AI cost over the last ${u.days} days, highest ${usd(max)} on ${fmtDate(peak.day)}`}>
              {u.daily.map((d, i) => (
                <div key={d.day} className={i === at ? "on" : undefined} onMouseEnter={() => setAt(i)}>
                  <span style={{ height: `${(d.cost_usd / max) * 100}%` }} />
                </div>
              ))}
            </div>
            <div className="axis"><span>{fmtDate(u.daily[0].day)}</span><span>{fmtDate(u.daily.at(-1)!.day)}</span></div>
          </div>
        )}
      </div>
      <div className="list" style={{ overflowX: "auto" }}>
        <table>
          <thead><tr><th>Task</th><th>Model</th><th className="num">Calls</th><th className="num">Input tokens</th><th className="num">Cache reads</th>
            <th className="num">Output tokens</th><th className="num">Audio min</th><th className="num">Avg latency</th><th className="num">Cost</th></tr></thead>
          <tbody>{u.by_model.map((r) => (
            <tr key={`${r.task}-${r.provider}-${r.model}`}>
              <td>{r.task}{r.local_cache_hits > 0 && <span className="small muted"> ({r.local_cache_hits} reused)</span>}</td>
              <td>{r.provider}:{r.model}</td><td className="num">{num(r.calls)}</td><td className="num">{num(r.input_tokens)}</td>
              <td className="num">{num(r.cache_read_tokens)}</td><td className="num">{num(r.output_tokens)}</td>
              <td className="num">{r.audio_minutes || ""}</td><td className="num">{r.avg_latency_ms ? `${(r.avg_latency_ms / 1000).toFixed(1)} s` : ""}</td>
              <td className="num">{usd(r.cost_usd, 4)}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </>
  );
}

function PolicyTab() {
  const { data: p, error, setData } = useApi<Policy>("/api/admin/policy");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  if (error) return <p className="error">{error}</p>;
  if (!p) return <Wait rows={5} />;
  const set = <K extends keyof Policy>(k: K, v: Policy[K]) => { setData({ ...p, [k]: v }); setMsg(null); };
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    try { setData(await api("/api/admin/policy", { method: "PUT", body: p })); setMsg("Policy saved. It applies to new meetings."); }
    catch (x: any) { setErr(x.message); }
  };
  return (
    <form className="panel" onSubmit={save}>
      <div className="form-grid">
        <div>
          <h2>Recording</h2>
          <label htmlFor="aj">Notetaker joins</label>
          <select id="aj" value={p.auto_join} onChange={(e) => set("auto_join", e.target.value)}>
            <option value="off">Never (uploads only)</option>
            <option value="organizer_opt_in">Meetings the organiser chooses</option>
            <option value="all">Every online meeting in connected calendars</option>
          </select>
          <label htmlFor="cm">Message the notetaker posts in the meeting chat</label>
          <textarea id="cm" rows={3} value={p.consent_message} onChange={(e) => set("consent_message", e.target.value)} minLength={20} maxLength={500} />
          <label htmlFor="pm">Processing</label>
          <select id="pm" value={p.processing_mode} onChange={(e) => set("processing_mode", e.target.value)}>
            <option value="standard">Standard: notes in about a minute</option>
            <option value="batch">Economy: half the AI price, notes within a few hours</option>
          </select>
          <label htmlFor="sl">Notes language</label>
          <select id="sl" value={p.summary_language} onChange={(e) => set("summary_language", e.target.value)}>
            <option value="auto">Same as the meeting</option>{LANGS.map(([c, l]) => <option key={c} value={c}>{l}</option>)}
          </select>
          <label htmlFor="te">Company terms, one per line</label>
          <textarea id="te" rows={4} value={p.terms.join("\n")} onChange={(e) => set("terms", e.target.value.split("\n"))} aria-describedby="teh" />
          <p id="teh" className="small muted" style={{ margin: "4px 0 0" }}>Product, project and people's names that get misheard. Up to 50. Adds about $0.05 to $0.08 per meeting hour; leave empty for no charge.</p>
        </div>
        <div>
          <h2>Privacy and retention</h2>
          <label htmlFor="ar">Delete recordings after (days, 0 = right after processing)</label>
          <input id="ar" type="number" min={0} max={3650} value={p.audio_retention_days} onChange={(e) => set("audio_retention_days", Number(e.target.value))} />
          <label htmlFor="tr">Delete transcripts after (days; notes are kept)</label>
          <input id="tr" type="number" min={1} max={3650} value={p.transcript_retention_days} onChange={(e) => set("transcript_retention_days", Number(e.target.value))} />
          <label className="check" style={{ marginTop: 16 }}>
            <input type="checkbox" checked={p.redact_pii} onChange={(e) => set("redact_pii", e.target.checked)} />
            Mask phone, card, PAN and Aadhaar numbers and email addresses in transcripts
          </label>
          <h2 style={{ marginTop: 22 }}>Sharing</h2>
          <label htmlFor="as">Email notes automatically to</label>
          <select id="as" value={p.auto_share} onChange={(e) => set("auto_share", e.target.value)}>
            <option value="off">Nobody</option><option value="owner">The meeting owner</option><option value="participants">All participants</option>
          </select>
          <label className="check" style={{ marginTop: 12 }}>
            <input type="checkbox" checked={p.share_external} onChange={(e) => set("share_external", e.target.checked)} />
            Allow sharing with people outside the organisation
          </label>
        </div>
      </div>
      {err && <p className="error">{err}</p>}
      {msg && <p className="note" role="status" style={{ marginTop: 14 }}>{msg}</p>}
      <button className="primary" style={{ marginTop: 16 }}>Save policy</button>
    </form>
  );
}

function UsersTab({ me }: { me: Me }) {
  const { data, error, reload } = useApi<U[]>("/api/admin/users");
  const [err, setErr] = useState<string | null>(null);
  const patch = (id: number, body: object) => api(`/api/admin/users/${id}`, { method: "PATCH", body }).then(reload).catch((x) => setErr(x.message));
  return (
    <>
      {(error || err) && <p className="error">{error || err}</p>}
      <p className="small muted">People join by signing in with company SSO. Turning someone off signs them out on their next request.</p>
      {!data && !error && <Wait />}
      <div className="list">
        <table>
          <thead><tr><th>Person</th><th>Role</th><th>Last sign-in</th><th>Access</th></tr></thead>
          <tbody>{data?.map((u) => (
            <tr key={u.id}>
              <td>{u.name || u.email}<div className="small muted">{u.email}</div></td>
              <td>
                <select aria-label={`Role for ${u.email}`} value={u.role} disabled={u.id === me.id} onChange={(e) => patch(u.id, { role: e.target.value })} style={{ width: "auto" }}>
                  <option value="member">Member</option><option value="admin">Admin</option>
                </select>
              </td>
              <td>{u.last_login ? `${fmtDate(u.last_login)}, ${fmtTime(u.last_login)}` : "Never"}</td>
              <td>
                <label className="check">
                  <input type="checkbox" checked={u.active !== false} disabled={u.id === me.id} onChange={(e) => patch(u.id, { active: e.target.checked })}
                    aria-label={`Access for ${u.email}`} />
                  {u.active !== false ? "Active" : "Turned off"}
                </label>
              </td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </>
  );
}

function AuditTab() {
  const { data, error } = useApi<Audit[]>("/api/admin/audit");
  return (
    <>
      {error && <p className="error">{error}</p>}
      {!data && !error && <Wait rows={5} />}
      <div className="list" style={{ overflowX: "auto" }}>
        <table>
          <thead><tr><th>When</th><th>Who</th><th>Action</th><th>On</th><th>Details</th></tr></thead>
          <tbody>{data?.map((a, i) => (
            <tr key={i}>
              <td style={{ whiteSpace: "nowrap" }}>{fmtDate(a.at)}, {fmtTime(a.at)}</td><td>{a.user ?? "System"}</td><td>{a.action.replace(/_/g, " ")}</td>
              <td>{a.target}</td><td className="small muted">{[...Object.entries(a.detail || {}).map(([k, v]) =>
                `${k.replace(/_/g, " ")}: ${Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v}`), a.ip && `from ${a.ip}`].filter(Boolean).join("; ")}</td>
            </tr>
          ))}</tbody>
        </table>
        {data?.length === 0 && <div className="empty">Nothing recorded yet.</div>}
      </div>
    </>
  );
}
