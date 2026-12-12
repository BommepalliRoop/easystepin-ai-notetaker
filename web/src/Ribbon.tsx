import type { ReactNode, Ref } from "react";
import { fmtClock } from "./api";

export type Seg = { id: number; speaker: string; start: number; end: number; text: string };
export type Pin = { kind: "decision" | "task"; seg: number; text: string };

/** The first six speakers get the logo's own colours (checked for colour blindness); the rest are grey, never a repeat. */
export const color = (tag: string) => `var(--s${parseInt(tag.replace(/\D/g, "") || "1")}, var(--muted))`;

/** Who spoke when, with each decision and action item pinned to the moment it was said. */
export default function Ribbon({ segs, duration, pins, label, onJump, playhead }: {
  segs: Seg[]; duration: number; pins: Pin[]; label: (tag: string) => ReactNode; onJump: (seg: number) => void;
  playhead?: Ref<HTMLDivElement>;
}) {
  const end = Math.max(duration, ...segs.slice(-5).map((s) => s.end), 1);
  const start = new Map(segs.map((s) => [s.id, s.start]));
  const tags = [...new Set(segs.map((s) => s.speaker))];
  const seek = (e: React.MouseEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const t = ((e.clientX - box.left) / box.width) * end;
    onJump((segs.findLast((s) => s.start <= t) ?? segs[0]).id);
  };
  const row = (kind: Pin["kind"], name: string) => {
    const ps = pins.filter((p) => p.kind === kind && start.has(p.seg));
    return ps.length > 0 && (
      <>
        <div className="rname muted">{name}</div>
        <div className="pins">
          {ps.map((p, i) => {
            const at = start.get(p.seg)! / end;
            return (
              <button key={i} type="button" className={`pin ${kind} ${at > 0.5 ? "left" : ""}`} style={{ left: `${at * 100}%` }}
                data-tip={p.text} aria-label={`${p.text}${/[.!?]$/.test(p.text) ? "" : "."} Said at ${fmtClock(start.get(p.seg)!)}`} onClick={() => onJump(p.seg)} />
            );
          })}
        </div>
      </>
    );
  };
  return (
    <div className="ribbon">
      <div>{tags.map((t) => <div key={t} className="rname"><span className="dot" style={{ background: color(t) }} />{label(t)}</div>)}</div>
      <div className="tracks" onClick={seek} aria-hidden="true">
        {tags.map((t) => (
          <svg key={t} viewBox={`0 0 ${end} 1`} preserveAspectRatio="none">
            <path d={`M0 .5H${end}`} className="rail" />
            <path d={segs.filter((s) => s.speaker === t).map((s) => `M${s.start} .5H${s.end}`).join("")} stroke={color(t)} />
          </svg>
        ))}
        {playhead && <div className="playhead" ref={playhead} />}
      </div>
      {row("decision", "Decisions")}
      {row("task", "Tasks")}
      <div />
      <div className="axis"><span>{fmtClock(0)}</span><span>{fmtClock(end)}</span></div>
    </div>
  );
}
