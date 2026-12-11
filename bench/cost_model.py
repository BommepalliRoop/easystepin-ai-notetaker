"""Per-meeting and monthly cost model.

    python bench/cost_model.py                       # projection from published prices + token estimates
    python bench/cost_model.py --from bench/results/bench-XXXX.json   # use MEASURED per-hour costs

Every input is a named assumption below so reviewers can challenge it. Output is markdown.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.pricing import BOT_PER_HOUR, STT, llm_cost  # noqa: E402

# ---- usage assumptions (per employee, per month) ----
MEETING_HOURS_PER_EMPLOYEE_WEEK = 10  # hours an employee spends in meetings
ATTENDEES_PER_MEETING = 4  # internal attendees: one recording serves all of them
RECORDED_SHARE = 0.6  # share of meetings that get recorded
BOT_SHARE = 0.7  # recorded via bot (rest: uploads / local recordings)
QA_QUESTIONS_PER_EMPLOYEE = 20
WEEKS_PER_MONTH = 4.33

# ---- token assumptions for a 60-minute meeting (projection only; the bench measures real values) ----
WORDS_PER_HOUR = 9000  # ~150 wpm
TOKENS_PER_WORD = 1.33
SILENCE_TRIMMED = 0.0  # not counted until real recordings show a saving (synthetic samples: 1.4%)
DEFAULT_STT = "assemblyai:assemblyai-stt-3-7"  # what .env.example selects
SYSTEM_TOKENS = 950
OUTPUT_TOKENS = 1800  # JSON notes + low-effort thinking
ESCALATION_RATE = 0.10  # share of meetings re-run on the stronger model
QA_IN, QA_OUT = 3000, 300

# ---- infrastructure (USD / month) ----
INFRA = {  # sized by employees; typical cloud list prices, adjust to your provider/region
    100: {"app+worker VM (4 vCPU/8 GB)": 70, "managed Postgres (2 vCPU)": 50, "object storage + backups": 5,
          "monitoring/logs": 10},
    500: {"app+worker VMs (2 × 4 vCPU/8 GB)": 140, "managed Postgres (4 vCPU)": 120, "object storage + backups": 15,
          "monitoring/logs": 25},
    1000: {"app+worker VMs (3 × 4 vCPU/8 GB)": 210, "managed Postgres (8 vCPU, HA)": 300,
           "object storage + backups": 30, "monitoring/logs": 40},
}


def projected_per_hour(stt_key=DEFAULT_STT, llm="anthropic:claude-haiku-5-5", esc="anthropic:claude-sonnet-5-5"):
    transcript = int(WORDS_PER_HOUR * TOKENS_PER_WORD * 1.03)  # +3% compact line prefixes, -fillers ~ net
    stt = STT[stt_key] * 60 * (1 - SILENCE_TRIMMED)
    base_llm = llm_cost(llm, transcript, OUTPUT_TOKENS, cache_write=SYSTEM_TOKENS)
    esc_llm = llm_cost(esc, transcript, OUTPUT_TOKENS, cache_write=SYSTEM_TOKENS)
    return {"stt": stt, "llm": base_llm + ESCALATION_RATE * esc_llm, "tokens_in": transcript + SYSTEM_TOKENS,
            "tokens_out": OUTPUT_TOKENS}


def naive_per_hour(stt_key=DEFAULT_STT, model="anthropic:claude-sonnet-5-5"):
    """4 separate calls, raw JSON transcript with float timestamps (~2x tokens), no caching, no trimming."""
    transcript = int(WORDS_PER_HOUR * TOKENS_PER_WORD * 2.0)
    return {"stt": STT[stt_key] * 60, "llm": 4 * llm_cost(model, transcript + 100, 800),
            "tokens_in": 4 * (transcript + 100), "tokens_out": 3200}


def monthly(per_hour_total: float, qa_cost: float, employees: int):
    meeting_hours = employees * MEETING_HOURS_PER_EMPLOYEE_WEEK * WEEKS_PER_MONTH / ATTENDEES_PER_MEETING * RECORDED_SHARE
    ai = meeting_hours * per_hour_total + employees * QA_QUESTIONS_PER_EMPLOYEE * qa_cost
    bot = meeting_hours * BOT_SHARE * BOT_PER_HOUR["recall"]
    infra = sum(INFRA[employees].values())
    return {"meeting_hours": meeting_hours, "ai": ai, "bot": bot, "infra": infra, "total": ai + bot + infra}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", help="bench JSON with measured costs")
    args = ap.parse_args()
    measured = None
    if args.src:
        cases = [c for c in json.loads(Path(args.src).read_text())["cases"] if c["duration_min"] > 0]
        hours = sum(c["duration_min"] for c in cases) / 60
        measured = {"stt": sum(c["stt"]["cost_usd"] for c in cases) / hours,
                    "llm": sum(c["llm"]["cost_usd"] for c in cases) / hours}
    p = measured or projected_per_hour()
    label = "MEASURED (bench)" if measured else "PROJECTION (published prices × estimated tokens)"
    qa = llm_cost("anthropic:claude-haiku-5-5", QA_IN, QA_OUT)
    out = [f"### Cost per meeting — {label}", "", "| | 30 min | 60 min |", "|---|---|---|",
           f"| Speech-to-text | ${p['stt'] / 2:.4f} | ${p['stt']:.4f} |",
           f"| LLM (notes, incl. escalation) | ${p['llm'] / 2:.4f} | ${p['llm']:.4f} |",
           f"| **Total AI** | **${(p['stt'] + p['llm']) / 2:.4f}** | **${p['stt'] + p['llm']:.4f}** |",
           f"| + meeting bot (Recall.ai), if used | ${BOT_PER_HOUR['recall'] / 2:.2f} | ${BOT_PER_HOUR['recall']:.2f} |", ""]
    if not measured:
        n = naive_per_hour()
        out += ["### Naive baseline vs optimised (projection, per 60-min meeting)", "",
                "| | Naive | Optimised | Saving |", "|---|---|---|---|",
                f"| LLM input tokens | {n['tokens_in']:,} | {p['tokens_in']:,} | {100 * (1 - p['tokens_in'] / n['tokens_in']):.0f}% |",
                f"| LLM output tokens | {n['tokens_out']:,} | {p['tokens_out']:,} | {100 * (1 - p['tokens_out'] / n['tokens_out']):.0f}% |",
                f"| LLM $ | ${n['llm']:.4f} | ${p['llm']:.4f} | {100 * (1 - p['llm'] / n['llm']):.0f}% |",
                f"| STT $ | ${n['stt']:.4f} | ${p['stt']:.4f} | {100 * (1 - p['stt'] / n['stt']):.0f}% |",
                f"| **Total AI $** | **${n['stt'] + n['llm']:.4f}** | **${p['stt'] + p['llm']:.4f}** | "
                f"**{100 * (1 - (p['stt'] + p['llm']) / (n['stt'] + n['llm'])):.0f}%** |", ""]
    out += ["### Monthly operating cost", "",
            f"Assumptions: {MEETING_HOURS_PER_EMPLOYEE_WEEK} h meetings/employee/week, {ATTENDEES_PER_MEETING} internal "
            f"attendees per meeting, {RECORDED_SHARE:.0%} recorded, {BOT_SHARE:.0%} of those via bot, "
            f"{QA_QUESTIONS_PER_EMPLOYEE} Q&A questions/employee/month.", "",
            "| Employees | Meeting-hours | AI (STT+LLM+Q&A) | Meeting bot | Infrastructure | **Total / month** | Per employee |",
            "|---|---|---|---|---|---|---|"]
    for e in (100, 500, 1000):
        m = monthly(p["stt"] + p["llm"], qa, e)
        out.append(f"| {e} | {m['meeting_hours']:,.0f} | ${m['ai']:,.0f} | ${m['bot']:,.0f} | ${m['infra']:,.0f} | "
                   f"**${m['total']:,.0f}** | ${m['total'] / e:.2f} |")
    out += ["", "### STT provider comparison (per 60-min meeting, published prices)", "",
            "| Provider / model | Diarization | $ / hour |", "|---|---|---|"]
    for k, v in STT.items():
        if not k.startswith("fake"):
            out.append(f"| {k} | {'no' if k.startswith('openai_compat') else 'yes'} | ${v * 60:.3f} |")
    out += ["", "### LLM comparison for the notes call (60-min meeting, same tokens)", "",
            "| Model | $ / meeting-hour |", "|---|---|"]
    t = projected_per_hour()
    for k in ("anthropic:claude-haiku-5-5", "anthropic:claude-sonnet-5-5", "anthropic:claude-opus-5-5",
              "anthropic:claude-haiku-4-5"):
        out.append(f"| {k} | ${llm_cost(k, t['tokens_in'], t['tokens_out']):.4f} |")
    print("\n".join(out))


if __name__ == "__main__":
    main()
