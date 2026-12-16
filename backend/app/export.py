"""Word export of meeting notes. PDF comes from the browser's print dialog, which handles every script and font."""
import io
import re

from docx import Document
from docx.shared import Cm, RGBColor

from .config import WEB

BLUE = RGBColor(0x0F, 0x52, 0xBA)


def _clean(s) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", str(s or ""))  # not allowed in XML


def _clock(s: float) -> str:
    h, r = divmod(int(s), 3600)
    return f"{h}:{r // 60:02d}:{r % 60:02d}" if h else f"{r // 60}:{r % 60:02d}"


def docx(m, segments) -> bytes:
    n, names = m.notes or {}, m.speaker_map or {}
    at = {s.idx: _clock(s.start) for s in segments}
    d = Document()

    def heading(text, level=1):
        for run in d.add_heading(_clean(text), level).runs:
            run.font.color.rgb = BLUE

    def cited(i):
        times = [at[r] for r in i.get("refs") or [] if r in at]
        return _clean(i.get("text")) + (f"  [{', '.join(times)}]" if times else "")

    logo = WEB / "brand" / "logo.png"
    if logo.exists():
        d.add_picture(str(logo), height=Cm(1.5))
    heading(m.title, 0)
    d.add_paragraph(f"{m.started_at:%d %B %Y}, {round((m.duration_s or 0) / 60)} min. EasyStepIn Notes.")
    people = [p.get("name") or p.get("email") for p in m.participants or []]
    if people:
        d.add_paragraph(_clean("Participants: " + ", ".join(people)))
    heading("Summary")
    d.add_paragraph(_clean(n.get("summary")))
    heading("Tasks")
    if items := n.get("action_items"):
        t = d.add_table(rows=1, cols=4, style="Light Grid Accent 1")
        for c, label in zip(t.rows[0].cells, ("Owner", "Task", "Due", "Status")):
            c.text = label
        for a in items:
            row = (names.get(a.get("owner"), a.get("owner")) or "Unassigned", a.get("task"),
                   ", ".join(filter(None, (a.get("due"), a.get("due_time"))))
                   or (f"As said: “{a['due_text']}”" if a.get("due_text") else ""), "Done" if a.get("done") else "Open")
            for c, v in zip(t.add_row().cells, row):
                c.text = _clean(v)
    else:
        d.add_paragraph("No tasks were agreed.")
    for key, label in (("decisions", "Decisions"), ("key_points", "Key points"), ("open_questions", "Open questions")):
        if n.get(key):
            heading(label)
            for i in n[key]:
                d.add_paragraph(cited(i), style="List Bullet")
    if segments:
        heading("Transcript")
        for s in segments:
            p = d.add_paragraph()
            p.add_run(f"{_clean(names.get(s.speaker, s.speaker))} {at[s.idx]}  ").bold = True
            p.add_run(_clean(s.text))
    d.add_paragraph("AI-generated from the meeting recording. Times in brackets show where each point was said.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
