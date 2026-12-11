import array
import base64
import hashlib
import hmac
import subprocess
import time
from datetime import date

from app import integrations, notes, pricing, stt
from app.stt import Seg


def test_silence_trim_and_timestamp_mapping(wav, tmp):
    out, total, billed, offset = stt.prepare(wav, tmp)
    assert abs(total - 12) < 0.2
    assert billed < total - 4, (billed, total)  # the 6 s gap shrinks to ~0.8 s
    assert abs(stt.duration(out) - billed) < 0.3
    # 3.5 s in trimmed audio is 0.5 s into the second tone, which starts at 9 s in the original
    assert abs(offset(3.5) - (9 - 0.4 + (3.5 - 3.4))) < 0.05
    assert offset(1.0) == 1.0


def _loud(path, t):
    """Is there sound at t seconds? Read by decoding everything, so it does not trust the file's own timestamps."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    part = array.array("h", raw[int(t * 16000) * 2:int((t + 0.1) * 16000) * 2])
    return len(part) > 1000 and max(map(abs, part)) > 500


def _audio(path, filters, *codec):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:duration=3", "-filter_complex", filters,
                    *codec, str(path)], check=True)
    return path


def test_recording_that_starts_and_ends_silent(tmp):
    src = _audio(tmp / "wait.wav", "adelay=10000,apad=pad_dur=8")  # 10 s silence, 3 s tone, 8 s silence
    out, total, billed, offset = stt.prepare(src, tmp)
    assert abs(total - 21) < 0.1 and billed < 5 and abs(stt.duration(out) - billed) < 0.1
    assert [_loud(out, t) for t in (0.3, 1.0, 3.5, 4.1)] == [False, True, True, False]
    assert abs(offset(1.0) - 10.2) < 0.05


def test_recording_with_a_gap_in_its_timestamps(tmp):
    """Screen recorders and browsers write no audio at all while muted, instead of silence."""
    src = _audio(tmp / "gap.mka", "asetpts='PTS+if(gt(T,1.5),7,0)/TB'", "-c:a", "pcm_s16le")
    out, total, billed, offset = stt.prepare(src, tmp)
    assert abs(total - 10) < 0.1 and abs(stt.duration(out) - billed) < 0.1
    second = next(t / 10 for t in range(17, 100) if _loud(out, t / 10))
    assert abs(offset(second) - 8.5) < 0.2


def test_silence_starting_just_before_zero_is_not_mispaired(monkeypatch):
    """ffmpeg reports a slightly negative start when the codec has a lead-in."""
    err = ("silence_start: -0.0065\nsilence_end: 5.0 | silence_duration: 5\n"
           "silence_start: 20.0\nsilence_end: 30.0 | silence_duration: 10\n")
    monkeypatch.setattr(stt.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", err))
    keep = stt.speech_intervals("x", 40.0)
    assert keep == [(0.0, 0.394), (4.6, 20.4), (29.6, 40.0)]


def test_merge_turns_and_compact():
    segs = [Seg("S1", 0, 2, "Hello"), Seg("S1", 2.5, 4, "team."), Seg("S2", 4.2, 6, "Um, hi hi everyone")]
    merged = notes.merge_turns(segs)
    assert [(s.speaker, s.text) for s in merged] == [("S1", "Hello team."), ("S2", "Um, hi hi everyone")]
    body = notes.compact([(i, s.speaker, s.start, s.text) for i, s in enumerate(merged)], {"S2": "Priya"})
    assert body.splitlines() == ["0|S1|00:00|Hello team.", "1|S2=Priya|00:04|hi everyone"]


SEGS = {0: "Let's ship the beta on Friday, everyone agreed.", 1: "Rahul, can you fix the login bug by Thursday?",
        2: "Sure, I'll fix the login bug.", 3: "Priya will send the pricing deck to the client."}


def _v(n, **kw):
    return notes.validate(n, SEGS, {"S1", "S2"}, {"S2": "Rahul Mehta"}, [{"name": "Priya Nair", "email": "p@x.com"}],
                          date(2026, 12, 8), **kw)


def test_validate_drops_uncited_and_flags_unsupported():
    out, rep = _v({"decisions": [{"text": "Ship the beta on Friday", "refs": [0]},
                                 {"text": "Hire three engineers", "refs": [99]},  # invented ref
                                 {"text": "Move the office to Pune", "refs": [3]}]})  # cited but unsupported
    texts = [(d["text"], d["confidence"]) for d in out["decisions"]]
    assert texts == [("Ship the beta on Friday", "high"), ("Move the office to Pune", "low")]
    assert rep["dropped"] == 1 and rep["low_support"] == 1


def test_validate_owners_and_dates():
    out, rep = _v({"action_items": [
        {"task": "Fix the login bug", "owner": "S2", "due": "2026-12-10", "due_text": "Thursday", "refs": [1, 2]},
        {"task": "Send the pricing deck to the client", "owner": "Priya", "due": "2019-01-01", "due_text": None, "refs": [3]},
        {"task": "Fix the login bug", "owner": "S2", "due": None, "due_text": None, "refs": [2]},  # duplicate
        {"task": "Send pricing deck", "owner": "Zed Unknown", "due": "not a date", "due_text": None, "refs": [3]}]})
    a = out["action_items"]
    assert [(x["owner"], x["due"]) for x in a] == [("Rahul Mehta", "2026-12-10"), ("Priya Nair", None), (None, None)]
    assert rep == {"dropped": 1, "low_support": 0, "unknown_owner": 1, "bad_due": 2, "items": 3}


def test_escalation_rule():
    assert not notes.needs_escalation({"dropped": 1, "low_support": 0, "unknown_owner": 0, "items": 9})
    assert notes.needs_escalation({"dropped": 2, "low_support": 1, "unknown_owner": 0, "items": 4})


def test_speaker_names_need_evidence():
    segs = {0: "Hi all, I'm Anita from finance.", 1: "Thanks."}
    got = notes.accept_speaker_names({"speaker_names": [
        {"tag": "S1", "name": "Anita Rao", "evidence_ref": 0},
        {"tag": "S2", "name": "Vikram", "evidence_ref": 1}]}, segs, {"S1", "S2"}, [], {})
    assert got == {"S1": "Anita Rao"}


def test_redaction():
    t = stt.redact("Mail me at a.b@x.com or call +91 98765 43210, PAN ABCDE1234F")
    assert "x.com" not in t and "98765" not in t and "ABCDE1234F" not in t


def test_svix_signature():
    secret = "whsec_" + base64.b64encode(b"k" * 24).decode()
    body, ts = b'{"event":"bot.done"}', str(int(time.time()))
    sig = base64.b64encode(hmac.new(b"k" * 24, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    h = {"webhook-id": "msg_1", "webhook-timestamp": ts, "webhook-signature": f"v1,{sig}"}
    assert integrations.verify_svix(secret, h, body)
    assert not integrations.verify_svix(secret, h, body + b" ")
    assert not integrations.verify_svix(secret, h | {"webhook-timestamp": str(int(time.time()) - 3600)}, body)


def test_platform_detection():
    assert integrations.detect_platform("https://us02web.zoom.us/j/123") == "zoom"
    assert integrations.find_join_url("Join: https://meet.google.com/abc-defg-hij now") == "https://meet.google.com/abc-defg-hij"


def test_pricing():
    assert abs(pricing.llm_cost("anthropic:claude-haiku-5-5", 10_000, 1_000, cache_read=2_000) - 0.00152) < 1e-9
    assert abs(pricing.stt_cost("deepgram:nova-3", 1800) - 0.156) < 1e-9


def test_hindi_and_telugu_words_stay_whole():
    assert notes.clean("कल की बात तो हो गई") == "कल की बात तो हो गई"  # was corrupted to "बातो"
    assert notes.clean("we we should go") == "we should go"
    assert notes.clean("రిలీజ్ రిలీజ్ వాయిదా") == "రిలీజ్ వాయిదా"
    src = "रिलीज़ अगले हफ्ते होगी"
    assert notes.support("मार्केटिंग बजट दोगुना करना", src) < 0.2 <= notes.support("रिलीज़ अगले हफ्ते", src)
    assert integrations.same_person("రవి కుమార్", {"name": "రవి కుమార్ రెడ్డి"})
    assert not integrations.same_person("రవి", {"name": "రాము"})
