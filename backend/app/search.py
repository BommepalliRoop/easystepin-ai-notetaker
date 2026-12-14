"""Meeting search and AI Q&A.

Retrieval is ACL-first: candidate chunks are restricted to meetings the user can read *inside the SQL
query*, before ranking, so no other meeting's text can ever reach the prompt. Ranking fuses pgvector
cosine similarity (local multilingual embeddings, $0) with Postgres full-text rank (RRF).
"""
import re

from sqlalchemy import delete, func, select

from . import ai
from .config import settings
from .models import Chunk, Meeting, Segment
from .notes import compact, est_tokens
from .security import readable_ids

CHUNK_CHARS = 900
FULL_CONTEXT_TOKENS = 30_000  # single-meeting Q&A sends the whole transcript (cached) below this size


def index_meeting(db, m: Meeting):
    db.execute(delete(Chunk).where(Chunk.meeting_id == m.id))
    segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id).order_by(Segment.idx)).all()
    names = m.speaker_map or {}
    windows, cur = [], []
    for s in segs:
        cur.append(s)
        if sum(len(x.text) for x in cur) >= CHUNK_CHARS:
            windows.append(cur)
            cur = cur[-1:]  # one-segment overlap keeps answers that straddle a boundary
    if cur and (not windows or cur != windows[-1][-1:]):
        windows.append(cur)
    rows = [(w[0].idx, w[-1].idx, w[0].start,
             " ".join(f"{names.get(x.speaker, x.speaker)}: {x.text}" for x in w)) for w in windows]
    if m.notes:  # the summary is a chunk too: cheap, high-signal context for cross-meeting questions
        n = m.notes
        rows.append((-1, -1, 0.0, f"Summary of '{m.title}': {n.get('summary', '')} Decisions: "
                     + "; ".join(d["text"] for d in n.get("decisions", []))
                     + " Tasks: " + "; ".join(a["task"] for a in n.get("action_items", []))))
    vecs = ai.embed([f"{m.title}. {r[3]}" for r in rows])
    db.add_all(Chunk(meeting_id=m.id, org_id=m.org_id, seg_from=a, seg_to=b, start=st, text=t, embedding=v)
               for (a, b, st, t), v in zip(rows, vecs))


def search(db, user, query: str, limit: int = 10, meeting_id: int | None = None) -> list[dict]:
    allowed = readable_ids(user)
    if meeting_id is not None:
        allowed = allowed.where(Meeting.id == meeting_id)
    base = select(Chunk.id).where(Chunk.meeting_id.in_(allowed))
    qvec = ai.embed([query])[0]
    vec_ids = db.scalars(base.order_by(Chunk.embedding.cosine_distance(qvec)).limit(30)).all()
    tsq = func.websearch_to_tsquery("simple", query)
    kw_ids = db.scalars(base.where(Chunk.tsv.op("@@")(tsq))
                        .order_by(func.ts_rank(Chunk.tsv, tsq).desc()).limit(30)).all()
    score: dict[int, float] = {}
    for ranked in (vec_ids, kw_ids):
        for rank, cid in enumerate(ranked):
            score[cid] = score.get(cid, 0) + 1 / (60 + rank)
    top = sorted(score, key=score.get, reverse=True)[:limit]
    if not top:
        return []
    rows = db.execute(select(Chunk, Meeting.title, Meeting.started_at).join(Meeting, Meeting.id == Chunk.meeting_id)
                      .where(Chunk.id.in_(top))).all()
    by_id = {c.id: (c, t, d) for c, t, d in rows}
    return [{"meeting_id": c.meeting_id, "title": t, "date": d.date().isoformat(), "seg_from": c.seg_from,
             "seg_to": c.seg_to, "start": c.start, "text": c.text, "score": round(score[c.id], 5)}
            for c, t, d in (by_id[i] for i in top if i in by_id)]


QA_SYSTEM = """You answer questions about the user's meetings for EasyStepIn Notes.
Use ONLY the meeting excerpts provided. Every line starts with its citation key in square brackets.
- Answer directly and concisely (max 150 words), in the language of the question.
- After each claim, cite the key of the line that says it, exactly as given, e.g. [m12:40].
- If the excerpts do not contain the answer, reply exactly: "I couldn't find that in your meetings."
- Never guess, never use outside knowledge, never invent names, dates or numbers.
Return JSON: {"answer": string, "citations": [string]} where citations are the keys you used."""

QA_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"},
                                              "citations": {"type": "array", "items": {"type": "string"}}},
             "required": ["answer", "citations"], "additionalProperties": False}


def ask(db, user, question: str, meeting_id: int | None = None) -> dict:
    context, keys = None, set()
    if meeting_id is not None:
        m = db.get(Meeting, meeting_id)
        allowed = db.scalar(readable_ids(user).where(Meeting.id == meeting_id))
        if not m or not allowed:
            raise PermissionError("meeting not found")
        segs = db.scalars(select(Segment).where(Segment.meeting_id == m.id).order_by(Segment.idx)).all()
        body = compact([(s.idx, s.speaker, s.start, s.text) for s in segs], m.speaker_map or {})
        if est_tokens(body) <= min(FULL_CONTEXT_TOKENS, settings().map_reduce_threshold_tokens):  # fits one call
            # Whole transcript as a cached block: follow-up questions read it at ~10% of the input price.
            lines = [f"[m{m.id}:{ln.split('|', 1)[0]}] {ln.split('|', 1)[1]}" for ln in body.split("\n") if ln]
            context = f"MEETING m{m.id}: {m.title} ({m.started_at.date()})\n" + "\n".join(lines)
            keys = {ln[1:ln.index("]")] for ln in lines}
    if context is None:
        hits = search(db, user, question, limit=8, meeting_id=meeting_id)
        if not hits:
            return {"answer": "I couldn't find that in your meetings.", "citations": []}
        parts = []
        for h in hits:
            mid = h["meeting_id"]
            if h["seg_from"] < 0:
                lines = [(f"m{mid}:summary", h["text"])]
            else:  # every line gets its own key, so a citation opens the line that says it, not the passage's first line
                names = db.get(Meeting, mid).speaker_map or {}
                lines = [(f"m{mid}:{x.idx}", f"{names.get(x.speaker, x.speaker)}: {x.text}") for x in db.scalars(
                    select(Segment).where(Segment.meeting_id == mid, Segment.idx.between(h["seg_from"], h["seg_to"]))
                    .order_by(Segment.idx))]
            lines = [(k, t) for k, t in lines if k not in keys]  # neighbouring passages overlap by one line
            keys.update(k for k, _ in lines)
            if lines:
                parts.append(f"MEETING m{mid}: {h['title']} ({h['date']})\n" + "\n".join(f"[{k}] {t}" for k, t in lines))
        context = "\n".join(parts)
    r = ai.complete(db, "qa", ai.models(db, user.org_id)["qa"], QA_SYSTEM, f"QUESTION: {question}", schema=QA_SCHEMA,
                    context=context, max_tokens=2000, org_id=user.org_id, meeting_id=meeting_id)
    # Keep only citations that were really in the context; strip invented ones from the text too.
    cited = [c.strip("[]") for c in r.data.get("citations", [])]
    valid = [c for c in dict.fromkeys(cited) if c in keys]
    answer = re.sub(r"\[(m\d+:[\w]+)\]", lambda mt: mt.group(0) if mt.group(1) in keys else "", r.data["answer"])
    out = []
    for c in valid:
        mid, seg = c[1:].split(":")
        out.append({"key": c, "meeting_id": int(mid), "segment": None if seg == "summary" else int(seg)})
    return {"answer": answer.strip(), "citations": out}
