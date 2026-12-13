# Research notes

The research behind the design and the cost analysis: what the challenge asks for, what each provider
charges, where sources disagree, and the decisions that followed. Researched 2026-12-07 and 2026-12-08.
**Re-check prices on the official pages before quoting them.**

## 1. The challenge

EasyStepIn AI Builder Challenge: ₹50,000 prize, 4 weeks, teams of up to 4. The task is a production-ready,
EasyStepIn-branded AI meeting notetaker.

**Product requirements**
- Teams, Google Meet and Zoom, with automated joining and recording, with consent
- Transcription with speaker identification
- Summaries, key points, action items with owners and deadlines, and decisions
- Multilingual support
- Meeting history with search and AI Q&A
- Automated sharing
- Calendar integration and scheduling
- SSO, RBAC and admin
- Retention and privacy policies
- Professional branded UX
- Scalable, cost-efficient architecture

**AI engineering to demonstrate**
- Token optimisation and model routing
- Prompt caching and context optimisation
- Hybrid and self-hosted models, and provider independence
- Batch processing
- Observability

**Cost analysis**, backed by real benchmarks
- Cost per 30-minute and 60-minute meeting
- Tokens consumed
- Comparison across providers
- Before and after optimisation
- Monthly cost for 100, 500 and 1,000 employees

**Deliverables:** working app, source, architecture docs, deployment instructions, security considerations
and the cost analysis.

**Finale:** 10 unseen recordings, scored on:
- WER and speaker attribution
- Summary quality
- Precision and recall of action items and decisions
- Hallucinations
- Tokens and cost per hour
- Speed and reliability
- UX, scalability, security and maintainability

What this implies:
- **Accuracy is judged per recording, so grounding matters more than prose quality.** Every note item cites
  transcript lines, and unsupported items are removed in code. This targets the hallucination and
  precision scores directly.
- **Cost per hour is scored, so we measure it rather than estimate it.** Every AI call is logged with tokens
  and cost, and `bench/run_bench.py` reproduces the judges' metrics on our own recordings.
- **The recordings are unseen and probably include Indian-English and Hindi-English speech.** Pick the STT
  provider on measured WER for that audio, not on its marketing.

## 2. Speech-to-text pricing

| Provider / model | Price found | Diarization | Notes |
|---|---|---|---|
| Deepgram Nova-3, pre-recorded, monolingual | $0.0043 / min | included | Read on the pricing page, 2026-12-11 |
| **Deepgram Nova-3, multilingual** | **$0.0052 / min** (used) | included (pricing page, 2026-12-11); +$0.002/min applies to live streaming only | Code-switching via `language=multi` |
| AssemblyAI STT 3.7 (`assemblyai-stt-3-7`) | $0.21 / h | +$0.02 / h | Key terms +$0.05 / h. Pricing page, 2026-12-11. Replaces Universal-3.5 Pro, which we first compared at the same price |
| AssemblyAI Universal-2 | $0.15 / h | +$0.02 / h | Used only for languages 3.7 does not cover, such as Tamil and Telugu |
| Sarvam Saaras v4, batch | ₹0.49 / min ($0.317 / h) | +₹0.10 / min ($0.065 / h) | 22 Indian languages and English; its FAQ adds 10% for detecting the language. ₹92.78 to the dollar, GST excluded. Read 2026-12-11 |
| AssemblyAI (old blog) | $0.27 / h flat | | Outdated; ignored |
| OpenAI gpt-4o-mini-transcribe | $0.003 / min | no | |
| OpenAI gpt-4o-transcribe | $0.006 / min | no | |
| OpenAI gpt-4o-transcribe-diarize | $2.50 / $10 per M tokens; per-minute price unconfirmed | yes | One aggregator reports a 2027-02-26 shutdown for whisper-1 and the 4o transcribe models (secondhand) |
| Groq whisper-large-v3-turbo | $0.04 / h, 10 s minimum per request | no | One blog says $0.02/h; Groq's own page says $0.04 |

Sources: [Deepgram pricing](https://deepgram.com/pricing), [Cloudflare Nova-3 listing](https://developers.cloudflare.com/workers-ai/models/nova-3),
[Gladia on Deepgram pricing](https://gladia.io/blog/deepgram-pricing), [AssemblyAI pricing](https://www.assemblyai.com/pricing),
[AssemblyAI pricing reference](https://www.assemblyai.com/docs/pricing), [OpenAI pricing](https://developers.openai.com/api/docs/pricing),
[gpt-4o-transcribe-diarize](https://developers.openai.com/api/docs/models/gpt-4o-transcribe-diarize),
[Sarvam pricing](https://docs.sarvam.ai/api/getting-started/pricing), [Sarvam speech FAQ](https://docs.sarvam.ai/api/speech-to-text/faq),
[Sarvam data retention](https://docs.sarvam.ai/api/platform/data-retention),
[Groq pricing](https://groq.com/pricing), [Groq whisper-large-v3-turbo](https://console.groq.com/docs/model/whisper-large-v3-turbo).

**Conclusion:** use Deepgram Nova-3 multilingual or AssemblyAI STT 3.7. Both have diarization and
language detection, and both are wired in. AssemblyAI is about 26% cheaper at list price. Whisper-based
options are 5-8× cheaper but have no speaker labels, and speaker attribution is scored, so they are a
fallback only.

**First live result (2026-12-11, one call):** Sarvam Saaras v4 in `codemix` mode, language detected, on the 32-second
`office_move_hinglish` sample. It misheard no words and gave all 7 turns to the right speaker, 17 seconds after we sent the
audio. WER is 2.6%, all of it number style ("1st" for "first", "1" for "एक"); it would be 9.0% if "office" for "ऑफिस" counted
as a mistake, so the benchmark now accepts listed words in either script, for every provider. This is one clean synthetic
clip: it shows the integration works, not how Sarvam does on real meetings.

## 3. Meeting bot pricing

| Option | Price | Notes |
|---|---|---|
| **Recall.ai** pay-as-you-go | **$0.50 / recording hour** (used; down from $0.70 in early 2026) | One API for Teams, Meet and Zoom. Built-in transcription +$0.15/h (not used). Storage free 7 days, then $0.05/h per 30 days. Larger bot machines +$0.10/h (4-core) or +$1.00/h (GPU). The free allowance (reportedly 5 hours) was unconfirmed. |
| Meeting BaaS | from $0.35 / h | third-party figure |
| Vexa.ai | $0.30 / h | third-party figure |
| Unipile | €0.30 / h | third-party figure |
| Native platform recordings (Graph, Zoom cloud recording, Meet in Drive) | $0 extra if licences include cloud recording | Built for Teams (below); Zoom and Meet not yet. The biggest cost lever |

Sources: [Recall.ai pricing](https://recall.ai/pricing), [Recall.ai 2026 pricing post](https://recall.ai/blog/new-recall-ai-pricing-for-2026),
[Recall.ai usage docs](https://docs.recall.ai/docs/bot-usage), [Unipile comparison](https://www.unipile.com/meeting-bot-api-pricing/),
[Recall vs Meeting BaaS vs Vexa calculator](https://apicostcalc.com/recall-ai-vs-meetingbaas-vs-vexa-cost-calculator.html).

**Conclusion:** at 1,000 employees the bot is about 52% of the monthly bill. That is more than all AI combined.

### Teams' own recordings through Microsoft Graph (checked 2026-12-13)

What the Graph v1.0 reference pages say, used for meetings without a bot:

- **Find the meeting:** `GET /me/onlineMeetings?$filter=JoinWebUrl eq '{joinWebUrl}'`, with the join URL encoded.
  It returns a `value` list holding the one meeting. Delegated permission: `OnlineMeetings.Read`.
- **Recordings:** `GET /me/onlineMeetings/{id}/recordings` lists `id`, `meetingId`, `createdDateTime`, `endDateTime` and
  `contentCorrelationId`. `GET …/recordings/{id}/content` returns the `video/mp4`. Delegated permission:
  `OnlineMeetingRecording.Read.All`. The catch: with delegated permissions, **only the meeting's organiser may download
  the content**, unless the tenant admin allows participants. Invitees can only list the recordings.
- **Transcripts:** `GET /me/onlineMeetings/{id}/transcripts` and `…/transcripts/{id}/content`, WebVTT by default, with
  each line tagged `<v Speaker Name>`. A recording and its transcript share `contentCorrelationId`. Delegated
  permission: `OnlineMeetingTranscript.Read.All`. Admins can turn off Graph access to transcripts, or speaker
  names in them; the request then gets a 403.
- **Limits:** every meeting type except live events. Meetings made with the create-onlineMeeting API that have no
  calendar event are not supported. Nothing is returned once the meeting has expired. A recurring series is one
  meeting with one link, so its recordings list holds every call in the series.
- **Cost:** "Starting August 25, 2025, the Teams APIs listed in this article are no longer metered, and no billing
  configuration is required". Licences were **not verified**: the licensing page didn't load. Cloud recording
  comes with the usual Microsoft 365 business plans, but check the tenant.
- **Timing:** no delay is documented. The worker looks every 10 minutes after the call.

Sources: [get onlineMeeting](https://learn.microsoft.com/en-us/graph/api/onlinemeeting-get?view=graph-rest-1.0),
[list recordings](https://learn.microsoft.com/en-us/graph/api/onlinemeeting-list-recordings?view=graph-rest-1.0),
[get callRecording](https://learn.microsoft.com/en-us/graph/api/callrecording-get?view=graph-rest-1.0),
[list transcripts](https://learn.microsoft.com/en-us/graph/api/onlinemeeting-list-transcripts?view=graph-rest-1.0),
[get callTranscript](https://learn.microsoft.com/en-us/graph/api/calltranscript-get?view=graph-rest-1.0),
[transcripts and recordings overview](https://learn.microsoft.com/en-us/microsoftteams/platform/graph-api/meeting-transcripts/overview-transcripts).

## 4. LLM pricing

From Anthropic's model table (via the Claude API skill, cached 2026-11-03):

| Model | Input / output per M tokens | Cache read | Notes |
|---|---|---|---|
| **Claude Haiku 5.5** | **$0.10 / $0.50** up to 100K prompt tokens; $0.50 / $2.50 above | 0.1× input | 1M context, 128K output. Adaptive thinking on by default, `effort` low-max. Tokenizer counts about 30% more tokens than Haiku 4.5. |
| Claude Sonnet 5.5 | $2 / $10 | $0.10 | Effort default `high`; `thinking: disabled` returns 400 |
| Claude Opus 5.5 | $4 / $20 | $0.20 | |
| Claude Haiku 4.5 | $1 / $5 | | Previous generation |

Applies to all Anthropic models: 5-minute cache writes cost 1.25×, 1-hour cache writes 2×, and the Batch API
is 50% off.

Gemini Flash was also checked as an alternative. The search returned fragmented snippets that couldn't be
tied to specific models, and price rises were scheduled around January 2027 (Vertex intro pricing
$0.75 / $3.75, then $1.50 / $7.50). Rejected as the default because the prices were unclear. It is still
reachable through the OpenAI-compatible gateway.
Sources: [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing), [Vertex AI pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing).

**Conclusion:** Haiku 5.5 at about $0.002 per meeting-hour makes the LLM almost free. Two things follow:
- Escalating to Sonnet when grounding fails is affordable, which improves accuracy at little cost.
- Self-hosting the LLM is about data residency, not cost.

## 5. Decisions and the alternatives we rejected

| Decision | Alternatives considered | Why |
|---|---|---|
| One structured LLM call for all note sections | One call per section (4×) | Sends the transcript once, and the model sees cross-references between sections |
| Grounding validation in code + escalate on failure | Bigger model for everything; LLM self-check | Deterministic and cheap, and it targets the hallucination score directly |
| Compact `id\|speaker\|mm:ss\|text` transcript | JSON segments | About half the tokens; short ids make citations easy to check |
| Map-reduce only above about 90K tokens | Always chunk | Single pass is more accurate; 90K stays under Haiku's 100K price step |
| Silence trimming before STT | Send raw audio | STT is 97% of AI cost; trimming cuts billed minutes when there are long pauses; timestamps are remapped. Not counted as a saving until measured |
| Postgres for data, queue, vectors and full-text | Redis + vector DB + search engine | One system to run and back up; `SKIP LOCKED` queue is transactional with the data |
| Local multilingual embeddings (MiniLM, 384-dim) | Paid embedding API | $0, data stays in-house, handles Hindi |
| Access filter inside SQL before ranking | Filter after retrieval | Stops other people's meetings from leaking into Q&A answers |
| Recall.ai for the bot | Build a bot per platform | One integration for three platforms within 4 weeks; native recordings are the next step |
| Admins can't read meetings they weren't in | Admins see everything | Privacy by default; usage figures are aggregates |

## 6. Open questions for the team

- Which STT is more accurate on Indian-English and Hindi-English audio? Benchmark AssemblyAI, Deepgram and Sarvam.
- Does EasyStepIn's Microsoft 365 licence include Teams cloud recording? Fetching Teams' own recordings through
  Graph is built, and removes the bot fee for Teams meetings that someone records.
- ~~Brand assets~~ Settled 2026-12-11: logo, colours (sapphire `#0F52BA`, lime `#ACDC04`, coral `#FF6B4A`) and the Outfit font
  taken from easystepin.com and used in the app, emails, Word export and print.
- Reference recordings for the benchmark: own meetings (with consent) or a public corpus such as AMI.
