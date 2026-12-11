import { useEffect, useRef, useState } from "react";
import { sendRecording } from "./api";

type Item = { file: File; details: object; error?: string };

/** Recordings on their way to the server. Kept outside the pages, so people can go on working while a large one is sent. */
export function useUploads() {
  const [items, setItems] = useState<Item[]>([]); // waiting, being sent, or failed
  const [percent, setPercent] = useState<number | null>(0);
  const busy = useRef(false);
  const next = items.find((i) => !i.error);

  useEffect(() => {
    if (!next || busy.current) return;
    setPercent(0);
    busy.current = true; // one after another: side by side they would only share the same connection
    sendRecording(next.file, next.details, setPercent).then(
      () => { busy.current = false; setItems((all) => all.filter((i) => i !== next)); window.dispatchEvent(new Event("esn:uploaded")); },
      (e) => { busy.current = false; setItems((all) => all.map((i) => (i === next ? { ...i, error: e.message } : i))); });
  }, [next]);

  useEffect(() => { // closing the tab would stop it
    if (!next) return;
    const ask = (e: BeforeUnloadEvent) => e.preventDefault();
    addEventListener("beforeunload", ask);
    return () => removeEventListener("beforeunload", ask);
  }, [!next]);

  const send = (files: File[], details: object) => setItems((all) => [...all, ...files.map((file) => ({ file, details }))]);
  const failed = items.filter((i) => i.error), more = items.length - failed.length - 1;
  const bar = items.length > 0 && (
    <section className="wrap uploads noprint" aria-label="Uploads">
      {next && (
        <div className="note">
          <p role="status">{percent === null ? "Waiting for the server. The upload goes on by itself."
            : `${percent < 100 ? "Uploading" : "Saving"} ${next.file.name}${more > 0 ? `, ${more} more to go` : ""}`}</p>
          <progress value={percent ?? undefined} max={100} aria-label="Upload progress" />
          <p className="small muted">You can use the other pages meanwhile. Keep this tab open.</p>
        </div>
      )}
      {failed.length > 0 && (
        <div className="error" role="alert">
          {failed.map((i, n) => <p key={n}><b>{i.file.name}</b> was not uploaded. {i.error}</p>)}
          <div className="row">
            <button onClick={() => setItems((all) => all.map((i) => ({ ...i, error: undefined })))}>Try again</button>
            <button className="link" onClick={() => setItems((all) => all.filter((i) => !i.error))}>Dismiss</button>
          </div>
        </div>
      )}
    </section>
  );
  return { send, bar };
}
