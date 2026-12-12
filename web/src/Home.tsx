import { useState } from "react";
import { api, fmtTime, isoDay, overdue, useApi } from "./api";
import { A, type Me } from "./App";
import { TaskList, type Ev, type Task } from "./Pages";

const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

export const greeting = (me: Me) => {
  const h = new Date().getHours();
  const first = me.name.includes("@") ? "" : me.name.trim().split(/[\s._]/)[0]; // a new account's name may come from its email
  return `Good ${h < 12 ? "morning" : h < 17 ? "afternoon" : "evening"}${first ? `, ${first[0].toUpperCase()}${first.slice(1)}` : ""}`;
};

/** What's ahead: tasks due within a week (yours first, then others' from your meetings) and the rest of today's meetings. */
export function useAhead(me: Me) {
  const tasks = useApi<Task[]>("/api/action-items");
  const cal = useApi<Ev[]>(me.calendar_connected ? "/api/calendar" : null);
  const week = isoDay(new Date(Date.now() + 7 * 864e5));
  const due = (tasks.data ?? []).filter((t) => t.due && t.due <= week)
    .sort((a, b) => Number(b.mine) - Number(a.mine) || a.due!.localeCompare(b.due!));
  const today = (cal.data ?? []).filter((e) => isoDay(new Date(e.start)) === isoDay(new Date()));
  const mine = due.filter((t) => t.mine), late = mine.filter((t) => overdue(t.due)).length; // the line speaks to you, so only yours
  const line = [late && `${plural(late, "task")} overdue`, mine.length - late && `${plural(mine.length - late, "task")} due within a week`,
    today.length && `${plural(today.length, "meeting")} today`].filter(Boolean).join(", ");
  return { due, today, line, reloadTasks: tasks.reload, reloadCal: cal.reload };
}

export function Overview({ me, ahead, failed }: {
  me: Me; ahead: ReturnType<typeof useAhead>; failed: { id: number; title: string }[];
}) {
  const [err, setErr] = useState<string | null>(null);
  const record = (e: Ev) => {
    setErr(null);
    api(`/api/calendar/${e.id}/record`, { body: { record: !e.record } }).then((r) => setErr(r.note ?? null)).catch((x) => setErr(x.message))
      .finally(ahead.reloadCal);
  };
  const offerCalendar = !me.calendar_connected && !me.calendar_lost && me.auto_join !== "off";
  const boxes = [
    ahead.due.length > 0 && (
      <section key="due" className="box">
        <h2>Due soon</h2>
        <TaskList tasks={ahead.due.slice(0, 5)} />
        <A to="/tasks" className="more">Open all tasks</A>
      </section>
    ),
    (failed.length > 0 || me.calendar_lost) && (
      <section key="needs" className="box needs">
        <h2>Needs you</h2>
        <ul>
          {me.calendar_lost && <li>The notetaker lost access to your calendar, so it won't join new meetings. <A to="/calendar">Connect it again</A></li>}
          {failed.slice(0, 5).map((m) => <li key={m.id}><A to={`/meetings/${m.id}`}>{m.title}</A> couldn't be processed.</li>)}
        </ul>
      </section>
    ),
    (ahead.today.length > 0 || offerCalendar) && (
      <section key="today" className="box today">
        <h2>Today</h2>
        {err && <p className="error" role="alert">{err}</p>}
        {me.calendar_connected ? (
          <ul>{ahead.today.map((e) => (
            <li key={e.id} className="ev">
              <span className="mtime">{fmtTime(e.start)}</span>
              <span>{e.meeting_id ? <A to={`/meetings/${e.meeting_id}`}>{e.title}</A> : e.title}</span>
              {e.platform && (
                <label className="check">
                  <input type="checkbox" checked={e.record} disabled={me.auto_join === "off"} onChange={() => record(e)}
                    aria-label={`Send the notetaker to ${e.title}`} />
                  Notetaker
                </label>
              )}
            </li>
          ))}</ul>
        ) : <p className="muted">Connect your calendar and the notetaker joins your meetings by itself. <A to="/calendar">Connect your calendar</A></p>}
      </section>
    ),
  ].filter(Boolean);
  return boxes.length > 0 && <div className="overview">{boxes}</div>;
}
