"""Audio preparation and speech-to-text providers.

Cost levers here:
  * transcode to 16 kHz mono Opus (~11 MB/hour): faster uploads, no quality loss for ASR;
  * drop silences longer than 2 s before STT (billed per audio minute), then map timestamps back;
  * sha256 of the source file, so a re-uploaded recording reuses the existing transcript.
"""
import bisect
import hashlib
import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

import httpx

from .config import settings
from .pricing import STT

log = logging.getLogger(__name__)


@dataclass
class Seg:
    speaker: str  # S1, S2 ...
    start: float
    end: float
    text: str


@dataclass
class Transcript:
    segments: list[Seg]
    language: str | None
    provider_model: str  # pricing key, e.g. "deepgram:nova-3"
    confidence: float | None = None  # 0-1, how sure the provider is of the words overall


class STTError(Exception):
    pass


class BadAudio(Exception):
    """The file itself is the problem, so trying again can't help. The message is shown to the person."""

    def __init__(self, why="This file has no sound we can read. It may be empty, damaged or cut off, or not be a recording at all."):
        super().__init__(why)


# ------------------------------------------------------------------ audio prep

def sha256_file(path: str | Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# Uploads come from people: without this list ffmpeg also opens playlists, which can point at other files on the server.
ONLY = ["-format_whitelist", "mov,mp3,wav,w64,ogg,flac,matroska,aac,amr,asf,avi,aiff,caf,au,mpeg,mpegts,flv,ac3,eac3"]


def has_sound(path: str | Path) -> bool:
    """Quick look at the file's header, to refuse a wrong upload while the person is still there."""
    try:
        return bool(subprocess.run(["ffprobe", "-v", "error", *ONLY, "-select_streams", "a", "-show_entries", "stream=index",
                                    "-of", "csv=p=0", str(path)], capture_output=True, timeout=60).stdout.strip())
    except subprocess.TimeoutExpired:
        return False


# Fills timestamp gaps (muted screen recordings have them) with silence, so that sample position equals time.
STEADY = "aresample=async=1:first_pts=0"
MAX_HOURS = 10  # AssemblyAI takes no more, and a file with damaged times can claim to last for years


def measure(path: str | Path) -> tuple[float, float]:
    """(seconds, average loudness in dB). Plays the file through: a header can be missing (browser recordings) or wrong
    (a recording that was cut off)."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *ONLY, "-i", str(path), "-vn", "-af", f"{STEADY},volumedetect",
                        "-t", str(MAX_HOURS * 3600 + 1), "-progress", "-", "-f", "null", "/dev/null"],
                       capture_output=True, text=True, errors="replace")
    us, db = re.findall(r"out_time_us=(\d+)", r.stdout), re.search(r"mean_volume: (-?[\d.]+)", r.stderr)
    if not us or not int(us[-1]) or not db:
        raise BadAudio
    if int(us[-1]) / 1e6 > MAX_HOURS * 3600:
        raise BadAudio(f"This recording is longer than {MAX_HOURS:g} hours. Split it and upload the parts.")
    return int(us[-1]) / 1e6, float(db[1])


def duration(path: str | Path) -> float:
    return measure(path)[0]


def speech_intervals(path: str | Path, total: float, mean_db=-20.0, min_silence=2.0, keep_margin=0.4) -> list[tuple[float, float]]:
    """Intervals to keep. Silences shorter than `min_silence` are left alone; longer ones shrink to 2*margin.

    Only near-total silence counts: at -35 dB, a person far from the microphone was cut out along with it. (Below -85 dB
    ffmpeg's 16-bit arithmetic rounds to zero, and then finds no silence at all.)"""
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *ONLY, "-i", str(path), "-vn", "-af",
                          f"{STEADY},silencedetect=noise={max(-85.0, min(-50.0, mean_db - 30))}dB:d={min_silence}", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]  # can be just below zero
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    keep, cur = [], 0.0
    for s, e in zip(starts, ends + [total] * (len(starts) - len(ends))):
        if s + keep_margin > cur:
            keep.append((cur, s + keep_margin))
        cur = max(cur, e - keep_margin)
    if cur < total:
        keep.append((cur, total))
    return [(round(a, 3), round(b, 3)) for a, b in keep if b - a > 0.05]


class OffsetMap:
    """Maps a timestamp in the trimmed audio back to the original recording."""

    def __init__(self, keep: list[tuple[float, float]]):
        self.orig_starts, self.trim_starts, acc = [], [], 0.0
        for a, b in keep:
            self.orig_starts.append(a)
            self.trim_starts.append(acc)
            acc += b - a

    def __call__(self, t: float) -> float:
        if not self.trim_starts:
            return t
        i = max(0, bisect.bisect_right(self.trim_starts, t) - 1)
        return round(self.orig_starts[i] + (t - self.trim_starts[i]), 3)


RATE = 16000


def _cut(decode: list[str], keep: list[tuple[float, float]], encode: list[str]):
    """Copy only the `keep` seconds from one ffmpeg to another, as raw samples.

    Cutting with ffmpeg's aselect/asetpts filters left the full original length in the file on some Linux builds.
    Raw samples carry no timestamps, so the result is the same everywhere."""
    with subprocess.Popen(decode, stdout=subprocess.PIPE) as dec, subprocess.Popen(encode, stdin=subprocess.PIPE) as enc:
        pos = 0  # samples
        for a, b in keep:
            a, b = round(a * RATE), round(b * RATE)
            for end, wanted in ((a, False), (b, True)):
                while pos < end and (buf := dec.stdout.read(2 * min(end - pos, 1 << 18))):
                    pos += len(buf) // 2
                    if wanted:
                        enc.stdin.write(buf)
        while dec.stdout.read(1 << 19):  # drain, so the decoder ends normally
            pass
    if dec.returncode or enc.returncode:
        raise STTError("ffmpeg could not prepare the audio")


def prepare(src: str | Path, out_dir: str | Path) -> tuple[Path, float, float, OffsetMap]:
    """Transcode (and maybe trim). Returns (audio_path, original_seconds, billed_seconds, offset_map)."""
    src, out = Path(src), Path(out_dir) / (Path(src).name.split(".")[0] + ".stt.ogg")
    total, mean_db = measure(src)
    keep = speech_intervals(src, total, mean_db) if settings().trim_silence else [(0.0, total)]
    kept = sum(b - a for a, b in keep)
    if kept > total * 0.95:  # <5% silence: not worth touching the audio
        keep, kept = [(0.0, total)], total
    ff, opus = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"], ["-c:a", "libopus", "-b:a", "24k", str(out)]
    mono = ["-vn", "-ac", "1", "-ar", str(RATE), "-af", STEADY]
    if keep == [(0.0, total)]:
        subprocess.run([*ff, *ONLY, "-i", str(src), *mono, *opus], check=True)
    else:
        _cut([*ff, *ONLY, "-i", str(src), *mono, "-f", "s16le", "-"], keep,
             [*ff, "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-", *opus])
    return out, total, kept, OffsetMap(keep)


# ------------------------------------------------------------------ PII redaction (policy: redact_pii)

_PII = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[PAN]"),
    (re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b"), "[ID number]"),  # Aadhaar-shaped
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[card number]"),
    (re.compile(r"(?:\+?\d{1,3}[ -]?)?\b\d{10}\b|\+?\d{1,3}[ -]\d{3,5}[ -]\d{3,5}[ -]?\d{0,5}"), "[phone]"),
]


def redact(text: str) -> str:
    for rx, label in _PII:
        text = rx.sub(label, text)
    return text


# ------------------------------------------------------------------ providers

def _deepgram(path: Path, language: str | None, terms: list[str] = ()) -> Transcript:
    s = settings()
    # Over 500 tokens of terms, Deepgram refuses the whole recording. len // 3 overestimates English and fits Hindi.
    budget = accumulate(len(t.encode()) // 3 + 1 for t in terms)
    terms = [t for t, used in zip(terms, budget) if used <= 450]
    params = {"model": s.deepgram_model, "diarize_model": "latest", "smart_format": "true", "punctuate": "true",
              "utterances": "true", "language": language or "multi",  # multi = code-switching (Hinglish etc.)
              "mip_opt_out": "true"}  # otherwise Deepgram keeps the audio to train its models
    if terms:
        params |= {"keyterm": terms, "redact_usage": "true"}  # otherwise the terms, often names, stay in its usage records
    r = httpx.post("https://api.deepgram.com/v1/listen", params=params, content=path.read_bytes(),
                   headers={"Authorization": f"Token {s.deepgram_api_key}", "Content-Type": "audio/ogg"},
                   timeout=900)
    if r.status_code != 200:
        raise STTError(f"deepgram {r.status_code}: {r.text[:300]}")
    j = r.json()
    segs = [Seg(f"S{u.get('speaker', 0) + 1}", u["start"], u["end"], u["transcript"].strip())
            for u in j["results"].get("utterances", []) if u["transcript"].strip()]
    ch = j["results"]["channels"][0] if j["results"].get("channels") else {}
    lang = ch.get("detected_language") or (ch.get("languages") or [None])[0]
    return Transcript(segs, lang, f"deepgram:{s.deepgram_model}" + ("+terms" if terms else ""),
                      (ch.get("alternatives") or [{}])[0].get("confidence"))


AAI_MODELS = ["assemblyai-stt-3-7", "universal-2"]  # the second only covers languages the first does not (Tamil, Telugu...)


def _assemblyai(path: Path, language: str | None, terms: list[str] = ()) -> Transcript:
    s = settings()
    h = {"authorization": s.assemblyai_api_key}
    base = "https://api.assemblyai.com/v2"
    with httpx.Client(timeout=300) as c:
        up = c.post(f"{base}/upload", headers=h, content=path.read_bytes())
        if up.status_code != 200:
            raise STTError(f"assemblyai upload {up.status_code}: {up.text[:300]}")
        body = {"audio_url": up.json()["upload_url"], "speaker_labels": True, "speech_models": AAI_MODELS, "disfluencies": False}
        body.update({"language_code": language} if language else {  # a silent recording is an empty transcript, not an error
            "language_detection": True,
            "language_detection_options": {"on_no_speech_detected": "fallback", "fallback_language": "en"}})
        if terms:
            body["keyterms_prompt"] = list(terms)
        r = c.post(f"{base}/transcript", headers=h, json=body)
        if r.status_code == 400 and "not available in this language" in r.text:  # it names what: do without that
            body = {k: v for k, v in body.items() if k not in r.text}
            r = c.post(f"{base}/transcript", headers=h, json=body)
        if r.status_code != 200:
            raise STTError(f"assemblyai {r.status_code}: {r.text[:300]}")
        t = r.json()
        url, j = f"{base}/transcript/{t['id']}", {"status": "timeout", "error": "no result within an hour"}
        for _ in range(1200):  # up to ~1 h
            try:
                r = c.get(url, headers=h)
            except httpx.TransportError:
                r = None  # a network blip must not throw away a transcription we already pay for
            if r is not None and r.status_code == 200 and r.json()["status"] in ("completed", "error"):
                j = r.json()
                break
            time.sleep(3)
        try:  # we have our copy: remove theirs (transcript and uploaded audio) instead of leaving it for 30 days
            c.delete(url, headers=h).raise_for_status()
        except httpx.HTTPError as e:
            log.warning("could not delete transcript %s at AssemblyAI: %s", t["id"], e)
    if j["status"] != "completed":
        raise STTError(f"assemblyai: {j.get('error')}")
    letters = {}
    segs = []
    # No turns: this language has no speaker labels. One unnamed speaker is better than losing what was said.
    for u in j.get("utterances") or [{"speaker": "A", **w} for w in j.get("words") or []]:
        tag = letters.setdefault(u["speaker"], f"S{len(letters) + 1}")
        segs.append(Seg(tag, u["start"] / 1000, u["end"] / 1000, u["text"].strip()))
    key = f"assemblyai:{j.get('speech_model_used')}"
    if key not in STT:  # a model we have no price for: count it as the dearer one, never as free
        key = f"assemblyai:{AAI_MODELS[0]}"
    return Transcript(segs, j.get("language_code"), key + ("+terms" if "keyterms_prompt" in body else ""), j.get("confidence"))


SARVAM_LANGS = set("en hi bn kn ml mr or pa ta te gu as ur ne kok ks sd sa sat mni brx mai doi".split())


def _sarvam_key(language: str | None) -> str:
    return "sarvam:saaras:v4" + ("" if language else "+detect")  # detecting the language costs extra


def _sarvam(path: Path, language: str | None, terms: list[str] = ()) -> Transcript:
    """Indian languages and English. It has no setting for company terms, so those only reach the notes. Called directly: Sarvam's SDK has no published licence and uploads every file as WAV.
    Sarvam has no way to delete a job; how long it keeps audio is set in its dashboard (docs/SECURITY.md)."""
    s = settings()
    if language and language not in SARVAM_LANGS:
        raise STTError(f"Sarvam does not support the language '{language}'")
    if duration(path) > 7200:
        raise STTError("Sarvam accepts at most 2 hours of audio")
    base, name = "https://api.sarvam.ai/speech-to-text/job/v1", "meeting.ogg"
    h = {"api-subscription-key": s.sarvam_api_key}  # for Sarvam only: the file links point at another company's storage
    with httpx.Client(timeout=300) as c:
        def call(method, url, **kw) -> httpx.Response:
            for _ in range(5):  # 429 = not accepted, so asking again can't pay twice; a 5xx might
                r = c.request(method, url, **kw)
                if r.status_code != 429:
                    break
                time.sleep(15)
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.TransportError(f"busy ({r.status_code})")  # worth another try, like a network blip
            if not r.is_success:
                raise STTError(f"sarvam {r.status_code}: {r.text[:300]}")  # never the URL: file links are signed
            return r
        job = call("POST", base, headers=h, json={"job_parameters": {
            "model": "saaras:v4", "mode": s.sarvam_mode, "with_diarization": True,
            "language_code": {"or": "od"}.get(language, language) + "-IN" if language else "unknown"}}).json()["job_id"]
        up = call("POST", f"{base}/upload-files", headers=h, json={"job_id": job, "files": [name]}).json()
        call("PUT", up["upload_urls"][name]["file_url"], content=path.read_bytes(),
             headers={"x-ms-blob-type": "BlockBlob", "Content-Type": "audio/ogg"})
        call("POST", f"{base}/{job}/start", headers=h)
        for _ in range(240):  # up to ~1 h. Slow on purpose: the starter plan allows 20 requests a minute across all workers
            time.sleep(15)
            try:
                j = call("GET", f"{base}/{job}/status", headers=h).json()
                if j["job_state"].lower() not in ("completed", "failed"):
                    continue
                files = j.get("job_details") or []
                done = next((d for d in files if d.get("state") == "Success" and d.get("outputs")), None)
                if not done:  # a "completed" job can still hold a failed file
                    raise STTError(f"sarvam: {next((d['error_message'] for d in files if d.get('error_message')), None) or j.get('error_message') or 'no transcript'}")
                f = done["outputs"][0]["file_name"]
                link = call("POST", f"{base}/download-files", headers=h, json={"job_id": job, "files": [f]}).json()
                out = call("GET", link["download_urls"][f]["file_url"]).json()
                break
            except httpx.TransportError:
                continue  # a blip must not throw away a transcription we already pay for
        else:
            raise STTError("sarvam: no result within an hour")
    entries = (out.get("diarized_transcript") or {}).get("entries") or []
    if not entries and (out.get("transcript") or "").strip():
        raise STTError("sarvam returned text without speakers")
    tags, segs = {}, []
    for e in entries:
        tag = tags.setdefault(e["speaker_id"], f"S{len(tags) + 1}")
        if e["transcript"].strip():
            segs.append(Seg(tag, e["start_time_seconds"], e["end_time_seconds"], e["transcript"].strip()))
    found = (out.get("language_code") or "").split("-")[0]
    return Transcript(segs, {"od": "or"}.get(found, found) or None, _sarvam_key(language))


# Whisper servers name the language in full ("english", "English"); the app uses codes, as the other services do.
# These are the app's own languages (LANGS in web/src/api.ts); any other name is kept as given.
_CODES = dict(zip("english hindi tamil telugu kannada marathi bengali german french japanese".split(),
                  "en hi ta te kn mr bn de fr ja".split()))


def _openai_compat(path: Path, language: str | None, terms: list[str] = ()) -> Transcript:
    """Groq / OpenAI / self-hosted Whisper servers. No diarization: every segment is S1."""
    import openai
    s = settings()
    client = openai.OpenAI(api_key=s.openai_stt_api_key, base_url=s.openai_stt_base_url, max_retries=3)
    with open(path, "rb") as f:
        r = client.audio.transcriptions.create(model=s.openai_stt_model, file=f, response_format="verbose_json",
                                               **({"language": language} if language else {}))
    segs = [Seg("S1", x.start, x.end, x.text.strip()) for x in (r.segments or []) if x.text.strip()]
    lang = getattr(r, "language", None)
    return Transcript(segs, _CODES.get((lang or "").lower(), lang), f"openai_compat:{s.openai_stt_model}")


fake_segments: list[dict] = []  # tests may set this instead of writing a sidecar file
fake_confidence: float | None = None


def _fake(path: Path, language: str | None, terms: list[str] = ()) -> Transcript:
    """Offline provider: reads `<recording-stem>.transcript.json` ([{speaker,start,end,text}]) next to the file.
    Timestamps are in original-recording time (the pipeline does not re-map them)."""
    side = path.parent / (path.name.split(".")[0] + ".transcript.json")
    data = json.loads(side.read_text()) if side.exists() else fake_segments
    return Transcript([Seg(**d) for d in data], language or "en", "fake:fake", fake_confidence)


PROVIDERS = {"deepgram": _deepgram, "assemblyai": _assemblyai, "sarvam": _sarvam, "openai_compat": _openai_compat, "fake": _fake}


def transcribe(path: Path, language: str | None = None, provider: str | None = None, terms: list[str] = ()) -> Transcript:
    s = settings()
    name = provider or s.stt_provider
    try:
        return PROVIDERS[name](Path(path), language, terms)
    except (httpx.HTTPError, STTError) as e:
        err = STTError(f"{name}: {e}")
        # Sarvam is never the spare: it covers fewer languages and can keep audio for good (docs/SECURITY.md).
        spare = next((p for p, key in (("assemblyai", s.assemblyai_api_key), ("deepgram", s.deepgram_api_key))
                      if key and p != name), None)
        if provider or not s.stt_fallback or not spare or name not in ("assemblyai", "deepgram", "sarvam"):
            raise err from e
        log.warning("%s; using %s instead", err, spare)
        return transcribe(path, language, spare, terms)
