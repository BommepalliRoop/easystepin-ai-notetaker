"""Generate synthetic meetings (macOS `say` voices) with exact reference transcripts, action items and decisions.
Usage: python bench/make_sample.py [out_dir] [case ...]

Synthetic speech is cleaner than real meetings, so these are regression cases, not an accuracy
claim. Real accuracy numbers must come from real recordings (e.g. the AMI meeting corpus).
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

def person(name):
    return {"name": name, "email": f"{name.lower()}@example.com"}


RELEASE = {
    "voices": {"S1": "Aman", "S2": "Flo (English (US))", "S3": "Daniel (English (UK))"},
    "names": {"S1": "Aman", "S2": "Flo", "S3": "Daniel"},
    "script": [
        ("S1", "Good morning everyone, I'm Aman. Let's do a quick review of the mobile app release.", 0.6),
        ("S2", "Hi, Flo here. The new onboarding flow is done, but the payment screen still crashes on older Android phones.", 0.6),
        ("S3", "This is Daniel. I looked at the crash yesterday. It's a memory issue in the image cache.", 0.6),
        ("S1", "Okay. Daniel, can you fix the crash before Thursday?", 0.5),
        ("S3", "Yes, I'll fix the payment screen crash by Thursday.", 0.7),
        ("S2", "Should we still release on the 20th, or wait a week?", 0.6),
        ("S1", "Let's decide now. We will move the release to the 27th of December, so QA gets a full week.", 0.6),
        ("S2", "Agreed. I'll update the release notes and inform the support team tomorrow.", 4.0),
        ("S3", "One more thing. We still don't know if the marketing team needs new screenshots.", 0.6),
        ("S1", "Good point. I'll check with marketing and share an answer by Monday. Thanks everyone.", 0.0),
    ],
    "ref": {
        "date": "2026-12-08T10:00:00+05:30",
        "title": "Mobile app release review",
        "participants": [{"name": "Aman", "email": "aman@example.com"}, {"name": "Flo", "email": "flo@example.com"},
                         {"name": "Daniel", "email": "daniel@example.com"}],
        "action_items": [
            {"task": "Fix the payment screen crash on older Android phones", "owner": "Daniel", "due": "2026-12-10"},
            {"task": "Update the release notes and inform the support team", "owner": "Flo", "due": "2026-12-09"},
            {"task": "Check with marketing whether new screenshots are needed and share an answer", "owner": "Aman",
             "due": "2026-12-14"},
        ],
        "decisions": ["Move the release to the 27th of December so QA gets a full week"],
    },
}

# Traps that make weak note-takers invent or misreport things: an idea that is rejected, a conditional offer, a joke,
# a task that changes owner, a deadline that is corrected later, and a decision that is reversed.
PLANNING = {
    "voices": {"S1": "Samantha (English (US))", "S2": "Rishi (English (India))", "S3": "Karen", "S4": "Daniel (English (UK))"},
    "names": {"S1": "Samantha", "S2": "Rishi", "S3": "Karen", "S4": "Daniel"},
    "script": [
        ("S1", "Good afternoon. I'm Samantha, and I'll run today's planning call for the customer portal.", 0.6),
        ("S2", "Hello all, Rishi here from engineering.", 0.5),
        ("S3", "Hi, this is Karen from customer support.", 0.5),
        ("S4", "And Daniel, looking after finance.", 0.8),
        ("S1", "First topic is support load. Karen, what are you seeing?", 0.6),
        ("S3", "Tickets went up from three hundred and ten in October to four hundred and sixty five in November. Most of them are password resets.", 0.7),
        ("S2", "That fits what we see. The reset email goes to spam for a lot of customers, because our mail domain isn't verified properly.", 0.6),
        ("S4", "Could we hire two more support agents?", 0.6),
        ("S1", "I don't think so. The budget is frozen until March, so hiring is off the table.", 0.6),
        ("S4", "Fair enough. Let's drop that idea.", 0.7),
        ("S1", "Rishi, can you get the mail domain verified?", 0.5),
        ("S2", "Yes, I'll verify the mail domain by Tuesday.", 3.5),
        ("S3", "I could also write a help article about password resets.", 0.5),
        ("S1", "Please do. When can you have it?", 0.4),
        ("S3", "I'll publish the password reset help article by Friday the eighteenth.", 0.6),
        ("S2", "Sorry, about my date. Tuesday is a holiday for us. Make it Wednesday for the mail domain.", 0.6),
        ("S1", "Wednesday is fine. Next topic is login. We've been discussing whether to build our own single sign on or buy one.", 0.7),
        ("S2", "Building it would take about ten weeks. Buying costs around four thousand dollars a year.", 0.6),
        ("S4", "At that price, buying is clearly cheaper than ten weeks of engineering.", 0.6),
        ("S1", "Then let's build it ourselves only if the vendor fails our security review. The decision is to buy.", 0.7),
        ("S3", "Agreed.", 0.4),
        ("S2", "Agreed from engineering too.", 0.6),
        ("S1", "Someone has to send the vendor our security questionnaire. Daniel, could you take that?", 0.5),
        ("S4", "I'm out next week, so I can't. Rishi knows the questions better anyway.", 0.6),
        ("S2", "Fine, I'll send the security questionnaire to the vendor by Monday.", 0.7),
        ("S4", "If the contract goes above five thousand dollars, I'd need to go to the board, but at four thousand we don't need that.", 0.7),
        ("S1", "Good. Now the launch date. Last week we said the fifteenth of January.", 0.6),
        ("S3", "That clashes with our annual customer conference. Support will be empty that week.", 0.6),
        ("S2", "A week later works better for engineering as well.", 0.5),
        ("S1", "Okay, so we change it. The portal launches on the twenty second of January, not the fifteenth.", 0.6),
        ("S4", "Great. And I'll fly everyone to Hawaii if it ships without bugs.", 0.5),
        ("S3", "We'll hold you to that joke, Daniel.", 4.0),
        ("S1", "One open point. Do we know whether existing customers have to set a new password when we switch the login?", 0.6),
        ("S2", "Honestly, I don't know yet. It depends on the vendor.", 0.6),
        ("S1", "Then we leave it open and come back to it next time. Thanks everyone, bye.", 0.0),
    ],
    "ref": {
        "date": "2026-12-10T14:00:00+05:30", "title": "Customer portal planning",
        "participants": [person(n) for n in ("Samantha", "Rishi", "Karen", "Daniel")],
        "action_items": [
            {"task": "Verify the mail domain", "owner": "Rishi", "due": "2026-12-16"},
            {"task": "Publish a password reset help article", "owner": "Karen", "due": "2026-12-18"},
            {"task": "Send the security questionnaire to the single sign on vendor", "owner": "Rishi", "due": "2026-12-14"},
        ],
        "decisions": ["Buy a single sign on product instead of building one",
                      "Launch the customer portal on the 22nd of January instead of the 15th"],
    },
}

HINGLISH = {
    "voices": {"S1": "Lekha", "S2": "Rishi (English (India))"},
    "names": {"S1": "Lekha", "S2": "Rishi"},
    "script": [
        ("S1", "नमस्ते, मैं लेखा बोल रही हूँ। आज हम नए ऑफिस के बारे में बात करेंगे।", 0.6),
        ("S2", "Hi Lekha, Rishi here. The new office internet connection is still not working.", 0.6),
        ("S1", "ठीक है। क्या आप इंटरनेट कंपनी से बात कर सकते हैं?", 0.6),
        ("S2", "Yes, I will call the internet company tomorrow.", 0.7),
        ("S1", "बहुत अच्छा। मैं सोमवार तक सबको नया पता भेज दूँगी।", 0.7),
        ("S2", "So are we moving on the first of January?", 0.6),
        ("S1", "हाँ, यह तय है। हम एक जनवरी को नए ऑफिस में जाएँगे।", 0.0),
    ],
    "ref": {
        "date": "2026-12-10T11:00:00+05:30", "title": "New office move", "notes_language": "en",
        "participants": [person("Lekha"), person("Rishi")],
        "action_items": [{"task": "Call the internet company", "owner": "Rishi", "due": "2026-12-11"},
                         {"task": "Send everyone the new address", "owner": "Lekha", "due": "2026-12-14"}],
        "decisions": ["Move to the new office on the 1st of January"],
        "same_words": {"ऑफिस": "office", "इंटरनेट": "internet", "कंपनी": "company", "जनवरी": "january"},
    },
}
CASES = {"release_review": RELEASE, "portal_planning": PLANNING, "office_move_hinglish": HINGLISH}


def dur(p) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(p)], capture_output=True, text=True, check=True).stdout)


def build(case: str, spec: dict, out: Path):
    tmp = Path(tempfile.mkdtemp())
    parts, segs, t = [], [], 0.0
    for i, (spk, text, gap) in enumerate(spec["script"]):
        aiff, wav = tmp / f"{i}.aiff", tmp / f"{i}.wav"
        subprocess.run(["say", "-v", spec["voices"][spk], "-o", str(aiff), text], check=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(aiff), "-ar", "16000", "-ac", "1", str(wav)],
                       check=True)
        d = dur(wav)
        if d < 0.2:
            raise RuntimeError(f"voice {spec['voices'][spk]} produced no speech for: {text}")
        segs.append({"speaker": spk, "start": round(t, 3), "end": round(t + d, 3), "text": text})
        parts.append(wav)
        t += d
        if gap:
            sil = tmp / f"{i}_gap.wav"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            f"anullsrc=r=16000:cl=mono:d={gap}", str(sil)], check=True)
            parts.append(sil)
            t += gap
    lst = tmp / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in parts))
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c:a", "pcm_s16le", str(out / f"{case}.wav")], check=True)
    ref = spec["ref"] | {"speaker_names": spec["names"], "segments": segs}
    (out / f"{case}.ref.json").write_text(json.dumps(ref, indent=2, ensure_ascii=False))
    print(f"wrote {case}.wav ({t:.1f}s) and reference")


def main(out_dir="bench/samples", *only):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for case in only or CASES:
        build(case, CASES[case], out)


if __name__ == "__main__":
    main(*sys.argv[1:])
