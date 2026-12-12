import { useEffect, useState, type RefObject } from "react";
import { fmtClock } from "./api";

const SPEEDS = [1, 1.5, 2];
const words = (s: number) => {
  const t = Math.floor(s), m = Math.floor(t / 60), plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
  return m ? `${plural(m, "minute")} ${plural(t % 60, "second")}` : plural(t, "second");
};

/** The recording in EasyStepIn's colours. The <audio> element does the work; these are its controls. */
export default function Player({ src, duration, audio, onTime }: {
  src: string; duration: number; audio: RefObject<HTMLAudioElement | null>; onTime: (t: number) => void;
}) {
  const [t, setT] = useState(0);
  const [end, setEnd] = useState(duration);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(() => Number(localStorage.getItem("esn:speed")) || 1); // kept for the next meeting

  useEffect(() => {
    const a = audio.current;
    if (a) a.playbackRate = a.defaultPlaybackRate = speed; // the default survives the audio being loaded
    localStorage.setItem("esn:speed", String(speed));
  }, [speed, audio]);

  return (
    <div className="player">
      <audio ref={audio} src={src} preload="metadata"
        onTimeUpdate={(e) => { setT(e.currentTarget.currentTime); onTime(e.currentTarget.currentTime); }}
        onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
        onLoadedMetadata={(e) => isFinite(e.currentTarget.duration) && setEnd(e.currentTarget.duration)} />
      <button type="button" className="play" aria-label={playing ? "Pause" : "Play"} aria-keyshortcuts="k"
        onClick={() => { const a = audio.current; if (a) (a.paused ? a.play() : a.pause()); }}>
        <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
          {playing ? <path d="M4 2h3v12H4zM9 2h3v12H9z" /> : <path d="M4 1.5v13L14 8z" />}
        </svg>
      </button>
      <input type="range" min={0} max={Math.ceil(end)} step={1} value={Math.floor(t)} aria-label="Position in the recording" aria-keyshortcuts="ArrowLeft ArrowRight"
        aria-valuetext={`${words(t)} of ${words(end)}`}
        onChange={(e) => { if (audio.current) audio.current.currentTime = Number(e.target.value); setT(Number(e.target.value)); }} />
      <span className="ptime">{fmtClock(t)} / {fmtClock(end)}</span>
      <div className="speeds" role="group" aria-label="Playback speed">
        {SPEEDS.map((s) => <button key={s} type="button" aria-pressed={speed === s} onClick={() => setSpeed(s)}>{s}×</button>)}
      </div>
    </div>
  );
}
