"""Text-only meetings for testing the notes stage with STT_PROVIDER=fake: one in Telugu, one in Hindi, one in Telugu
mixed with English, and English meetings of 5 to 180 minutes with tasks and decisions spread through them.

    python bench/make_text_cases.py OUT_DIR
    STT_PROVIDER=fake python bench/run_bench.py --cases OUT_DIR

Each case is <name>.ref.json plus <name>.ogg: pink noise as long as the meeting, because the app skips a silent
recording, and with STT_PROVIDER=fake the transcript comes from the reference. Not for testing speech-to-text.
All meetings are on Wednesday 9 December 2026. The long meetings repeat made-up status talk between their items.
"""
import json
import random
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

DAY = date(2026, 12, 9)  # a Wednesday
AFTER = {"tomorrow": 1, "Thursday": 1, "Friday": 2, "Monday": 5}


def due(said: str) -> str:
    return (DAY + timedelta(days=AFTER[said])).isoformat()


# (title, {speaker: name}, [(speaker, line)], [(task, owner, said)], [decision])
TELUGU = ("December sales review", {"S1": "Srinivas", "S2": "Lakshmi", "S3": "Kiran"}, [
    ("S1", "అందరికీ నమస్కారం. నేను శ్రీనివాస్. ఈ రోజు మనం డిసెంబర్ సేల్స్ రివ్యూ చేద్దాం."),
    ("S2", "నేను లక్ష్మి. ఈ నెల హైదరాబాద్ లో అమ్మకాలు పది శాతం పెరిగాయి, కానీ విజయవాడ లో తగ్గాయి."),
    ("S3", "నేను కిరణ్. విజయవాడ లో మన డిస్ట్రిబ్యూటర్ కి స్టాక్ సమయానికి అందలేదు."),
    ("S1", "కిరణ్, డిస్ట్రిబ్యూటర్ తో మాట్లాడి సమస్య ఏంటో తెలుసుకోగలవా?"),
    ("S3", "సరే, నేను శుక్రవారం లోపు డిస్ట్రిబ్యూటర్ తో మాట్లాడతాను."),
    ("S2", "కొత్త ధరల జాబితా ఎప్పుడు పంపాలి? జనవరి ఒకటి నుండి ధరలు మారతాయి కదా."),
    ("S1", "అవును. నిర్ణయం ఇది: కొత్త ధరలు జనవరి ఒకటో తేదీ నుండి అమలులోకి వస్తాయి."),
    ("S2", "అయితే నేను కొత్త ధరల జాబితాని రేపు అందరు డీలర్లకి పంపిస్తాను."),
    ("S3", "ఇంకో విషయం. ట్రేడ్ ఫెయిర్ లో మనం స్టాల్ తీసుకోవాలా వద్దా?"),
    ("S1", "ఈ సంవత్సరం బడ్జెట్ లేదు, కాబట్టి మనం ట్రేడ్ ఫెయిర్ కి వెళ్ళడం లేదు."),
    ("S1", "లక్ష్మి, డిసెంబర్ అమ్మకాల రిపోర్ట్ సోమవారం లోపు తయారు చేయగలవా?"),
    ("S2", "తప్పకుండా, సోమవారం లోపు రిపోర్ట్ పంపిస్తాను."),
    ("S1", "సరే, అందరికీ ధన్యవాదాలు."),
], [("Talk to the Vijayawada distributor about the late stock", "Kiran", "Friday"),
    ("Send the new price list to all dealers", "Lakshmi", "tomorrow"),
    ("Prepare the December sales report", "Lakshmi", "Monday")],
    ["New prices take effect from the 1st of January", "Do not take a stall at the trade fair this year"])

HINDI = ("Website relaunch", {"S1": "Rajesh", "S2": "Pooja", "S3": "Imran"}, [
    ("S1", "नमस्ते सबको। मैं राजेश हूँ। आज हम वेबसाइट के नए डिज़ाइन पर बात करेंगे।"),
    ("S2", "मैं पूजा हूँ। नया होम पेज लगभग तैयार है, बस मोबाइल पर तस्वीरें धीरे खुलती हैं।"),
    ("S3", "मैं इमरान हूँ। तस्वीरों का साइज़ कम करना पड़ेगा।"),
    ("S1", "ठीक है इमरान, तस्वीरों वाला काम गुरुवार तक कर दोगे?"),
    ("S3", "हाँ, मैं गुरुवार तक तस्वीरों का साइज़ कम कर दूँगा।"),
    ("S2", "लॉन्च की तारीख क्या रखें? पहले पंद्रह दिसंबर सोचा था।"),
    ("S1", "पंद्रह को टेस्टिंग पूरी नहीं होगी। फ़ैसला यह है कि वेबसाइट बाईस दिसंबर को लॉन्च होगी।"),
    ("S2", "तो मैं कल ग्राहकों को नई तारीख का ईमेल भेज दूँगी।"),
    ("S3", "क्या हमें पुराने ब्लॉग पोस्ट भी नई साइट पर ले जाने हैं?"),
    ("S1", "अभी नहीं, उस पर अगले महीने सोचेंगे।"),
    ("S1", "पूजा, टेस्टिंग की चेकलिस्ट सोमवार तक बना दोगी?"),
    ("S2", "हाँ, सोमवार तक मैं चेकलिस्ट बना दूँगी।"),
    ("S1", "बढ़िया, धन्यवाद सबको।"),
], [("Reduce the size of the images on the mobile site", "Imran", "Thursday"),
    ("Email customers the new launch date", "Pooja", "tomorrow"),
    ("Make the testing checklist", "Pooja", "Monday")],
    ["Launch the website on the 22nd of December"])

TENGLISH = ("Sprint planning", {"S1": "Anil", "S2": "Divya", "S3": "Ravi"}, [
    ("S1", "Hi everyone, నేను Anil. ఈ రోజు sprint planning చేద్దాం."),
    ("S2", "Divya here. Login page bug ఇంకా fix కాలేదు, users complaints పెరుగుతున్నాయి."),
    ("S3", "నేను Ravi. ఆ bug నేను చూసాను, session timeout వల్ల వస్తోంది."),
    ("S1", "Ravi, ఆ bug Thursday లోపు fix చేయగలవా?"),
    ("S3", "Sure, Thursday లోపు login bug fix చేస్తాను."),
    ("S2", "Release ఈ Friday నా, లేక next week ఆ?"),
    ("S1", "Decision ఏంటంటే, release ని next Tuesday కి move చేస్తున్నాం, testing కి time కావాలి."),
    ("S2", "OK, అయితే నేను release notes రేపు update చేస్తాను."),
    ("S3", "Dashboard redesign గురించి ఏమైనా decide చేశామా?"),
    ("S1", "ఇంకా లేదు, client feedback వచ్చాక చూద్దాం."),
    ("S1", "Divya, test cases Monday లోపు ready చేయగలవా?"),
    ("S2", "Yes, Monday లోపు test cases ready చేస్తాను."),
    ("S1", "Thanks all, meeting ఇక్కడితో ముగిద్దాం."),
], [("Fix the login page bug caused by the session timeout", "Ravi", "Thursday"),
    ("Update the release notes", "Divya", "tomorrow"),
    ("Get the test cases ready", "Divya", "Monday")],
    ["Move the release to next Tuesday so testing gets time"])

# For bench/decisions_bench.py. In these three nothing is decided.
CHECK_IN = ("Support check-in", {"S1": "Meena", "S2": "Ravi", "S3": "Priya"}, [
    ("S1", "Hi all, Meena here. Let's go round quickly."),
    ("S2", "Ravi here. Chat volume was normal this week, about two hundred a day."),
    ("S3", "Hi, it's Priya. Email replies are back under four hours since the new templates went in."),
    ("S1", "Good. Anything on the refund backlog?"),
    ("S2", "It's at thirty eight, it was sixty last Friday. It's going down on its own."),
    ("S3", "The help center search got a few complaints, mostly from people on tablets."),
    ("S1", "Is that new?"),
    ("S3", "No, we've had those since summer."),
    ("S2", "Someone asked whether we'd ever do phone support. I said I didn't know."),
    ("S1", "Neither do I, honestly. That's a budget question for next year."),
    ("S3", "Nothing else from me."),
    ("S1", "Same here. Thanks both, have a good weekend."),
], [], [])

IDEAS = ("Ideas for the spring campaign", {"S1": "Karen", "S2": "Daniel", "S3": "Flo"}, [
    ("S1", "Hi, Karen here. Today is only about collecting ideas for spring."),
    ("S2", "Daniel here. We could do a photo contest, those went well two years ago."),
    ("S3", "Flo here. Or a discount for teams that switch from the monthly to the yearly plan."),
    ("S1", "I like the contest more, but it's a lot of work to judge."),
    ("S2", "We could let customers vote."),
    ("S3", "Votes get gamed, we saw that with the logo poll."),
    ("S1", "True. What about a webinar series?"),
    ("S2", "Maybe. The last one had forty people, which isn't much."),
    ("S3", "It depends on the speaker, I think."),
    ("S1", "Okay, these are all good. I have the contest, the discount and the webinars on my list."),
    ("S2", "Do we know the budget yet?"),
    ("S1", "Not yet, finance hasn't said anything. Thanks, that's it for today."),
], [], [])

HINDI_STATUS = ("Training update", {"S1": "Rajesh", "S2": "Pooja"}, [
    ("S1", "नमस्ते, मैं राजेश हूँ। ट्रेनिंग का हाल बताइए।"),
    ("S2", "मैं पूजा हूँ। इस महीने अठारह लोगों ने ट्रेनिंग पूरी की, पिछले महीने बारह थे।"),
    ("S1", "अच्छा। लोग क्या कह रहे हैं?"),
    ("S2", "ज़्यादातर को वीडियो पसंद आए, पर कुछ को लगता है कि वे बहुत लंबे हैं।"),
    ("S1", "हाँ, यह मैंने भी सुना है।"),
    ("S2", "एक सवाल आया था कि क्या ट्रेनिंग तेलुगु में भी होगी।"),
    ("S1", "पता नहीं, अभी इस पर कोई बात नहीं हुई है।"),
    ("S2", "बाक़ी सब वैसा ही चल रहा है।"),
    ("S1", "ठीक है, धन्यवाद।"),
], [], [])

# In these two the group settles things without saying "decide" or "agreed".
QUIET = ("Customer day planning", {"S1": "Anil", "S2": "Divya", "S3": "Kiran"}, [
    ("S1", "Anil here. Two weeks to the customer day, so let's sort out what's open."),
    ("S2", "Hi, Divya. We have sixty two sign-ups so far."),
    ("S3", "Kiran here. Do we do it at the office or at the hotel?"),
    ("S2", "The office only takes fifty."),
    ("S1", "Hotel, then."),
    ("S3", "Good, they still have the big room."),
    ("S2", "Lunch was a bit slow last year, by the way."),
    ("S3", "That was the buffet line."),
    ("S2", "And the talks, do we record them?"),
    ("S1", "Last time nobody watched the recordings."),
    ("S3", "Right, it was eleven views or so."),
    ("S1", "Then no recordings this year."),
    ("S2", "Fine by me."),
    ("S1", "Great, thanks both."),
], [], ["Hold the customer day at the hotel", "Do not record the talks this year"])

HINDI_QUIET = ("Holiday hours", {"S1": "Imran", "S2": "Lakshmi"}, [
    ("S1", "मैं इमरान हूँ। त्योहार की छुट्टियों की बात करते हैं।"),
    ("S2", "मैं लक्ष्मी हूँ। सोमवार को ऑफिस खुला रखें या बंद?"),
    ("S1", "पिछले साल सोमवार को कोई ग्राहक नहीं आया था।"),
    ("S2", "तो बंद रखते हैं।"),
    ("S1", "हाँ, ठीक है।"),
    ("S2", "फ़ोन लाइन का क्या करें?"),
    ("S1", "वह चालू रहेगी, इमरजेंसी के लिए।"),
    ("S2", "अच्छा। कैंटीन वाले पूछ रहे थे कि कितने लोग आएँगे।"),
    ("S1", "अभी पता नहीं।"),
    ("S2", "ठीक है, धन्यवाद।"),
], [], ["Keep the office closed on Monday", "Keep the phone line on for emergencies"])

PEOPLE = {"S1": "Roop", "S2": "Ravi", "S3": "Priya", "S4": "Meena"}
TASKS = [("update the onboarding emails", "Friday"), ("send the invoice report to finance", "Monday"),
         ("fix the search timeout on the reports page", "Thursday"), ("book the venue for the team offsite", "tomorrow"),
         ("review the data export permissions", "Friday"), ("write the release notes for version four", "Monday"),
         ("call the payment gateway about failed refunds", "Thursday"),
         ("prepare the hiring plan for the support team", "Friday"),
         ("check the backup restore on the staging server", "Monday"), ("share the customer survey results", "tomorrow")]
DECISIONS = ["move the quarterly review to the fourteenth of January", "keep the current pricing for existing customers",
             "use the new design for the mobile app", "stop the weekly status email and use the dashboard instead"]
SIZE = {5: (2, 1), 30: (4, 2), 60: (6, 3), 180: (10, 4)}  # minutes: (tasks, decisions)
AREAS = ["billing", "onboarding", "search", "the mobile app", "reporting", "notifications", "the admin panel",
         "data export", "payments", "the help center"]
TALK = ["{a} had {n} support tickets this week, {t} last week.", "Page load time for {a} is {d} seconds on average.",
        "About {n} people use {a} every day now.", "The {team} team says feedback on {a} is mostly positive.",
        "Most questions about {a} are about how to {v}.", "I looked at the {a} numbers, nothing unusual there.",
        "Okay, thanks.", "Makes sense.", "Right, let's continue.", "Good to know."]


def talk(rnd: random.Random) -> str:
    return rnd.choice(TALK).format(
        a=rnd.choice(AREAS), n=rnd.randint(40, 900), d=f"{rnd.randint(1, 4)}.{rnd.randint(0, 9)}",
        t=rnd.choice(["up from", "down from", "about the same as"]), team=rnd.choice(["sales", "support", "design"]),
        v=rnd.choice(["change the language", "download a receipt", "invite a colleague", "export a report"]))


def long_meeting(minutes: int):
    rnd, (n_tasks, n_dec) = random.Random(minutes), SIZE[minutes]
    lines = [("S1", "Good morning, I'm Roop and I'll chair today's operations review."), ("S2", "Hi, Ravi here."),
             ("S3", "Priya here."), ("S4", "Hello, this is Meena.")]
    lines += [(rnd.choice(list(PEOPLE)), talk(rnd)) for _ in range(minutes * 12 - 4)]  # a line every 5 s
    owners = ["S2", "S3", "S4"]
    items = [("task", i) for i in range(n_tasks)] + [("decision", i) for i in range(n_dec)] + [("trap", 0)]
    rnd.shuffle(items)
    actions, decisions, step = [], [], len(lines) // (len(items) + 1)
    for k, (kind, i) in reversed(list(enumerate(items, 1))):  # from the end, so earlier positions stay put
        if kind == "task":
            (task, said), who = TASKS[i], owners[i % 3]
            when = "tomorrow" if said == "tomorrow" else f"by {said}"
            new = [("S1", f"{PEOPLE[who]}, can you {task}?"), (who, f"Yes, I'll {task} {when}.")]
            actions.append((task[0].upper() + task[1:], PEOPLE[who], said))
        elif kind == "decision":
            new = [("S1", f"Let's decide this now. We will {DECISIONS[i]}."), ("S2", "Agreed.")]
            decisions.append(DECISIONS[i][0].upper() + DECISIONS[i][1:])
        else:  # a team deadline: nobody owns it (your first test with Qwen made Roop its owner)
            new = [("S1", "We need to complete the dashboard by Friday.")]
        lines[k * step:k * step] = new
    lines.append(("S1", "That's all for today, thanks everyone."))
    return f"Operations review, {minutes} minutes", PEOPLE, lines, actions, decisions


def write(out: Path, name: str, case, seconds_per_line: float, language: str):
    title, people, lines, actions, decisions = case
    segs = [{"speaker": s, "start": round(i * seconds_per_line, 1), "end": round((i + 1) * seconds_per_line - 0.5, 1),
             "text": t} for i, (s, t) in enumerate(lines)]
    # language: what the fake speech-to-text reports, as a real one would hear it (else it says "en")
    ref = {"date": f"{DAY}T10:00:00+05:30", "title": title, "language": language, "notes_language": "en",
           "participants": [{"name": n, "email": f"{n.lower()}@example.com"} for n in people.values()],
           "speaker_names": people, "segments": segs, "decisions": decisions,
           "action_items": [{"task": t, "owner": o, "due": due(said)} for t, o, said in actions]}
    (out / f"{name}.ref.json").write_text(json.dumps(ref, ensure_ascii=False, indent=1))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"anoisesrc=color=pink:amplitude=0.3:sample_rate=16000:duration={segs[-1]['end'] + 1}",
                    "-ac", "1", "-c:a", "libopus", "-b:a", "6k", str(out / f"{name}.ogg")], check=True)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    (out / "languages").mkdir(parents=True, exist_ok=True)
    (out / "long").mkdir(exist_ok=True)
    for name, case, language in [("telugu", TELUGU, "te"), ("hindi", HINDI, "hi"), ("telugu_english", TENGLISH, "te")]:
        write(out / "languages", name, case, 6, language)
    for minutes in SIZE:
        write(out / "long", f"meeting_{minutes:03d}_min", long_meeting(minutes), 5, "en")
    print("cases in", out / "languages", "and", out / "long")
