# Cost analysis

> **Status: PROJECTION.** These figures are published unit prices multiplied by estimated token and audio
> volumes. They are not yet measured on live providers. Running the benchmark with real keys (below) replaces
> every estimate with measured values, and every number on this page should be refreshed from it before the
> finale. Prices were checked on 2026-12-08, speech-to-text again on 2026-12-11.

## Headline

| | Per 60-min meeting | Per 30-min meeting |
|---|---|---|
| Speech-to-text (AssemblyAI STT 3.7 with speaker labels, the default) | $0.2300 | $0.1150 |
| LLM notes (Haiku 5.5, including 10% escalations to Sonnet 5.5) | $0.0068 | $0.0034 |
| **Total AI cost** | **$0.2368** | **$0.1184** |
| Meeting bot (Recall.ai), only for bot-recorded meetings | $0.50 | $0.25 |
| Company terms, only if an admin lists any (AssemblyAI; Deepgram is $0.078 an hour) | $0.05 | $0.025 |
| LLM tokens, input (of which 950 cached system prompt) | ~13,300 | ~7,100 |
| LLM tokens, output | ~1,800 | ~900 |

Token counts use 1.33 tokens per word. Haiku 5.5's tokenizer counts about 30% more tokens for the same
text, so the LLM line may be up to 30% low until measured. That is still under one cent per meeting-hour.

**After optimisation, speech-to-text is 97% of AI cost.** The LLM is under one cent per meeting-hour, so
further LLM savings barely matter. The real levers are the STT provider and how meetings get recorded.

## Before and after optimisation (60-min meeting)

"Naive" is what a straightforward build does: send the raw JSON transcript to Sonnet 5.5 in four separate
calls (summary, decisions, actions, key points), with no caching and no audio preprocessing.

| | Naive | Optimised | Saving |
|---|---|---|---|
| LLM input tokens | 96,160 | 13,279 | 86% |
| LLM output tokens | 3,200 | 1,800 | 44% |
| LLM cost | $0.2243 | $0.0068 | 97% |
| STT cost | $0.2300 | $0.2300 | 0% |
| **Total AI cost** | **$0.4543** | **$0.2368** | **48%** |

Both columns use the same speech-to-text provider, so the saving comes only from the LLM design. With Deepgram Nova-3
in both columns it is $0.5363 against $0.3188, a 41% saving.

Where the saving comes from:

| Step | Tokens or $ removed |
|---|---|
| Compact `id\|speaker\|mm:ss\|text` lines instead of JSON segments with float timestamps | about half the transcript tokens |
| One structured call instead of four | transcript sent once instead of four times |
| Haiku 5.5 by default, Sonnet only when grounding validation fails | about 20× cheaper per token on 90% of meetings |
| Cached system prompt; cached transcript for follow-up Q&A | cache reads at about 10% of the input price |
| Silence trimming before STT | **Counted as 0.** Measured on our three synthetic samples it removes 1.4% (0%, 0% and 6.3%), and nothing once background noise is added, because it only cuts what is silent beyond doubt. Real meetings with long pauses may save more; the benchmark measures it |
| Dedupe identical uploads by sha256; local cache for re-runs and translations | repeat work costs $0 |
| Economy mode (Batch API) | another 50% off the LLM line, for meetings that can wait a few hours |

### One notetaker per meeting

With 4 attendees who all use the app, one bot per attendee would cost 4 × $0.50 for the bot and 4 × $0.2368 for AI: **$2.95 per
meeting-hour. One shared notetaker costs $0.74, which is 75% less.** This is arithmetic on the unit prices below; that only
one bot is booked is covered by a test with 10 people booking at once.

## Monthly cost by company size

Assumptions, all in `bench/cost_model.py`:

- 10 hours of meetings per employee per week, with 4 internal attendees per meeting.
- 60% of meetings recorded, 70% of those by bot.
- 20 Q&A questions per employee per month.

| Employees | Meeting-hours / month | AI (STT + LLM + Q&A) | Meeting bot | Infrastructure | **Total / month** | Per employee |
|---|---|---|---|---|---|---|
| 100 | 650 | $155 | $227 | $135 | **$517** | $5.17 |
| 500 | 3,248 | $773 | $1,137 | $300 | **$2,210** | $4.42 |
| 1,000 | 6,495 | $1,547 | $2,273 | $580 | **$4,400** | $4.40 |

With Deepgram Nova-3 instead, the totals are $570, $2,476 and $4,933.

Infrastructure covers app VMs, managed Postgres, storage, backups and monitoring at typical cloud list prices.
The breakdown is in the script. For comparison, commercial AI notetakers list business plans at roughly $10-30 per user per
month (check current pricing).

## Provider comparison

Speech-to-text, per meeting-hour at published prices:

| Provider / model | Speaker labels | $ / hour |
|---|---|---|
| Deepgram Nova-3 (multilingual) | yes | $0.312 |
| AssemblyAI STT 3.7 (+ diarization) | yes | $0.230 |
| AssemblyAI Universal-2 (+ diarization), used for languages 3.7 lacks | yes | $0.170 |
| Sarvam Saaras v4, language set / detected | yes | $0.382 / $0.413, plus GST |
| OpenAI gpt-4o-mini-transcribe | no | $0.180 |
| Groq whisper-large-v3-turbo | no | $0.040 |

LLM for the notes call, same tokens, per meeting-hour:

| Model | $ / meeting-hour |
|---|---|
| Claude Haiku 5.5 | $0.0022 (+ escalations = $0.0068) |
| Claude Haiku 4.5 | $0.0223 |
| Claude Sonnet 5.5 | $0.0446 |
| Claude Opus 5.5 | $0.0891 |
| Self-hosted open model (vLLM on one GPU) | fixed GPU cost, about $0 marginal |

At 1,000 employees the whole LLM bill, Q&A included, is about $50 a month, so self-hosting the LLM is a **data-residency
choice, not a cost one**. The gateway supports it with one setting (`LLM_EXTRACT=openai:<model>` plus
`OPENAI_BASE_URL`).

Other providers the app supports, at their list prices (checked 2026-12-13) and the same token counts. Input is
counted as uncached, and their tokenizers count differently, so these are estimates until `bench/run_bench.py`
measures them with real keys:

| Model | $ / meeting-hour |
|---|---|
| OpenAI gpt-6-luna | $0.0022 |
| Groq gpt-oss-20b / gpt-oss-120b | $0.0029 / $0.0057 |
| Mistral Small (`mistral-small-latest`) | $0.0031 |
| OpenAI gpt-5.4-nano / gpt-5.4-mini | $0.0049 / $0.0181 |
| DeepSeek `deepseek-flash`, peak hours (half off-peak) | $0.0062 |
| Gemini 3.5 Flash-Lite | $0.0085 |
| Gemini 3.8 Flash (doubles on 2027-01-01) | $0.0167 |
| DeepSeek `deepseek-v4-pro`, peak hours | $0.0247 |
| Qwen4-Max | $0.0280 |
| Gemini 4 Carbon | $0.0892 |
| OpenAI gpt-6.3-astra | $0.1784 |

Qwen Plus and Flash and OpenRouter's models have no published price we could check. Their calls are recorded with
tokens, and the admin page shows them as "not priced" rather than $0.

## Where to cut next (ranked by money)

1. **The meeting bot, about 52% of the total at 1,000 employees.** Teams, Zoom and Meet can record natively
   when the licences include it. Pulling those recordings through Microsoft Graph, the Zoom recording API or
   Google Drive would remove the $0.50/hour bot fee for those meetings. A self-hosted bot is another option,
   at the cost of maintenance.
2. **STT choice, about 34%.** AssemblyAI STT 3.7 is 26% cheaper than Deepgram Nova-3 at list price, so it is the default.
   Pick on measured WER and speaker accuracy for Indian-English and Hindi-English audio, not on price alone.
   Run the benchmark with both. Sarvam is built for Indian languages but costs 66-80% more than AssemblyAI, so it has to
   be clearly more accurate on real recordings to become the default.
3. **Economy (batch) mode** halves the LLM line. That is small in dollars but free to turn on.

## Unit prices and sources

| Item | Price used | Source |
|---|---|---|
| Claude Haiku 5.5 | $0.10 / $0.50 per M tokens in/out; cache read $0.01; $0.50 / $2.50 above 100K prompt tokens | Anthropic model table (via the Claude API skill, cached 2026-11-03) |
| Claude Sonnet 5.5 | $2 / $10 | same |
| Claude Opus 5.5 | $4 / $20 | same |
| Batch API | 50% off | Anthropic docs |
| Deepgram Nova-3 multilingual | $0.0052 / min, + $0.0013 with company terms | deepgram.com/pricing |
| AssemblyAI STT 3.7 / Universal-2 | $0.21 / $0.15 per hour + $0.02 diarization, + $0.05 with company terms | assemblyai.com/pricing (2026-12-11) |
| Sarvam Saaras v4, batch with speakers | ₹0.59 / min, +₹0.049 / min to detect the language; GST excluded; ₹92.78 to the dollar | docs.sarvam.ai pricing and speech FAQ (2026-12-11); frankfurter.dev (2026-12-10) |
| Groq whisper-large-v3-turbo | $0.04 / hour, 10 s minimum | groq.com/pricing |
| OpenAI gpt-4o-mini-transcribe | $0.003 / min | OpenAI pricing page |
| Recall.ai | $0.50 / recording hour | recall.ai/pricing |

All prices are in `backend/app/pricing.py`. **Re-check them on the providers' pages before presenting**:
prices change. Deepgram's pricing page lists diarization as included for recorded audio and shows no different rate for
requests that opt out of model training, which ours do; confirm both on the first invoice.

## Producing measured numbers

1. Put recordings in `bench/samples/` (or a folder you pass with `--cases`). Each recording needs a
   `<name>.ref.json` reference: a human-checked transcript with speakers, action items and decisions; see the
   bundled example. Use real meetings with participants' consent, or a public corpus such as AMI.
2. Add keys to `.env`, then run the benchmark: `python bench/run_bench.py --baseline`.
3. `bench/results/` gets JSON and markdown with, per recording:
   - accuracy: WER, speaker accuracy, action-item and decision precision/recall, owner and due-date accuracy, and items removed as unsupported
   - cost: tokens (input, cache reads and writes, output), cost and processing time, optimised and naive side by side
4. To get monthly figures from the measurements: `python bench/cost_model.py --from bench/results/<file>.json`.

In production the admin page shows the same metrics live: cost per meeting-hour, cache-hit share, success rate
and latency, per model and task.
