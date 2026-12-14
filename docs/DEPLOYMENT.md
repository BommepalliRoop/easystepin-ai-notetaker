# Deployment

Target: one Linux host with Docker, a domain (for example `notes.easystepin.com`) and HTTPS in front.
That setup handles a few hundred employees. Scaling notes are at the end.

## 1. Accounts and keys

| What | Where | Put in `.env` |
|---|---|---|
| AI for the notes | Anthropic (console.anthropic.com → API keys) by default, or OpenAI, Google Gemini, DeepSeek, Alibaba Qwen, Mistral, Groq or OpenRouter: set `LLM_EXTRACT`, `LLM_ESCALATE` and `LLM_QA` to `<provider>:<model>` (examples in `.env.example`). Each company's admin can also enter its own key under Admin, AI provider, which needs `FERNET_KEY`, or pick a server of your own (vLLM, Ollama) once you list its address in `OWN_AI_SERVERS` (see `.env.example`) | `ANTHROPIC_API_KEY`, or that provider's `<PROVIDER>_API_KEY`; `OWN_AI_SERVERS` |
| Speech-to-text | AssemblyAI, Deepgram or Sarvam dashboard. For Sarvam, **first** set Settings → Workspace → Data policy → Model APIs to **No retention**: it keeps data indefinitely until you do, and the change does not reach older data | `STT_PROVIDER`, and `ASSEMBLYAI_API_KEY`, `DEEPGRAM_API_KEY` or `SARVAM_API_KEY` |
| Meeting bot | Recall.ai dashboard, API keys page: create an API key **and** a verification secret (`whsec_...`; it can be shown only once). Then add a webhook endpoint `https://<domain>/webhooks/recall` and subscribe it to the bot status events. Accounts from before 2025-12-15 use the endpoint's own signing secret | `RECALL_API_KEY`, `RECALL_REGION`, `RECALL_WEBHOOK_SECRET` |
| Zoom recordings, without the bot (optional) | A Server-to-Server OAuth app made by your Zoom account's admin: see [Zoom cloud recordings](#zoom-cloud-recordings-optional-no-bot) | `ZOOM_ACCOUNT_ID`, `ZOOM_CLIENT_ID`, `ZOOM_CLIENT_SECRET` |
| Email | Notes from someone who signed in with Microsoft go out from their own mailbox, through Microsoft Graph (`Mail.Send`, below). Everything else goes through any SMTP relay (Microsoft 365, Google Workspace, SES, SendGrid) | `SMTP_*` |

**Which speech service for which language?** AssemblyAI (the default) is the cheapest for English, Hindi and the Hindi-English mix.
**Don't use it for Telugu, Kannada or Bengali**: it falls back to an older model, and its documentation expects more than half the
words to be wrong (25-50% for Tamil). Set `STT_PROVIDER` to `sarvam` or `deepgram` if those languages are common, and
measure with `bench/run_bench.py` first.

For Zoom, the consent message in the chat needs **Continuous Meeting Chat** to be on in the host's Zoom settings.

### Microsoft Entra ID (sign-in + Outlook calendar + Teams meetings)

1. In the Entra admin centre, go to App registrations → New registration. Choose single tenant.
2. Set the redirect URI to Web: `https://<domain>/auth/callback/microsoft`.
3. Under Certificates & secrets, create a client secret.
4. Under API permissions, add Microsoft Graph delegated permissions: `openid`, `email`, `profile`,
   `offline_access`, `Calendars.ReadWrite`, `Mail.Send` (to email the notes from the sender's own mailbox), and for
   Teams' own recordings `OnlineMeetings.Read`, `OnlineMeetingRecording.Read.All` and
   `OnlineMeetingTranscript.Read.All`. Then grant admin consent for the organisation. Do it **before** deploying:
   sign-in asks for all of them, and the two `.Read.All` ones need an administrator's approval, so until it's given
   nobody can sign in. People who signed in before `Mail.Send` was added must sign in again.
5. Put the values in `.env`:
   - `MICROSOFT_CLIENT_ID` and `MICROSOFT_CLIENT_SECRET`
   - `MICROSOFT_TENANT`: the **tenant id**. Don't use `organizations`, or any company's accounts could sign in.

**Teams meetings without the Recall.ai bot.** With `RECALL_API_KEY` empty, Teams meetings still get notes: Teams
records the meeting itself, and once the call has ended the worker downloads that recording through Graph and keeps
only its sound. Teams' transcript gives the speakers' names. No bot joins, and nothing is paid to Recall.ai.

- Teams has to record the meeting. Someone in the call presses Record (Record and transcribe, for names), or the
  organiser turns on "Record and transcribe automatically" in the meeting options. Your Teams meeting policy must
  allow cloud recording, and transcription for names.
- Teams lets only the meeting's organiser download its recording. So only meetings organised by someone who has
  signed in to the app with Microsoft, with Record turned on in the app's calendar, are fetched. An attendee who
  turns Record on is told this.
- The worker looks every 10 minutes after the call ends. After 12 hours with no recording, the meeting says
  "Nobody recorded this meeting in Teams". If it turns up later, Process again fetches it.

### Google Workspace (optional, for Google sign-in, Calendar and Meet)

1. In Google Cloud console, create an OAuth client of type Web application. Set the redirect URI to
   `https://<domain>/auth/callback/google`.
2. Under APIs and services, enable the Google Calendar API, the Google Meet REST API and the Google Drive API.
3. Configure the consent screen as Internal, with scopes `openid`, `email`, `profile`,
   `https://www.googleapis.com/auth/calendar.events`, `https://www.googleapis.com/auth/meetings.space.readonly`
   and `https://www.googleapis.com/auth/drive.meet.readonly`. The last one is a restricted scope: if your Workspace
   admin limits apps' access to Drive, mark this app as trusted (admin console, Security, API controls) **before**
   deploying, or Google refuses the whole sign-in, not only the Meet part.
4. Put the values in `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

**Google Meet without the Recall.ai bot.** When `RECALL_API_KEY` is empty, a Meet meeting that someone chose to record is
not joined by a bot. Meet records the call itself, and about every 10 minutes after it starts the app looks for the
recording and, once Meet has saved it, downloads it from the organizer's Drive. Only the sound is kept. If Meet made a
transcript too, speakers get their names from it. For this to work:

- Someone in the call must press Record, or the organizer turns on auto-recording in the calendar event (Video call
  options, Meeting records, Record the meeting). Auto-recording starts only when the host or a co-host joins from a
  browser. Nothing recorded within 12 hours: the meeting shows "Nobody recorded this meeting in Google Meet."
- Recording needs Business Standard or higher (or Enterprise, Essentials, Education Plus, Workspace Individual), and
  the admin must allow it. Speaker names need transcripts, which Essentials and Enterprise Essentials don't have.
- The meeting's **organizer** must sign in to the app with Google: Google shows a call and its recording only to its organizer.
- Anyone who signed in before these scopes were added must sign out and in again: their old sign-in doesn't cover Meet.

### Zoom cloud recordings (optional, no bot)

Zoom records the meeting itself, and the app downloads that recording once the meeting is over. No bot joins, and
Recall.ai isn't needed. This is used for Zoom meetings while `RECALL_API_KEY` is empty.

What it needs:
- **Someone records to the cloud.** The host presses Record, then Record to the cloud, or the admin turns on
  Settings, Recording, **Automatic recording**, "In the cloud". Zoom tells everyone in the call that it is recording.
- **Zoom Pro, Business, Education or Enterprise.** The free plan has no cloud recording.
- **The meeting is hosted in your company's Zoom account.** Calls hosted by other companies can't be fetched.
- **The meeting is on a signed-in person's Outlook or Google calendar, with Record ticked.** Only `zoom.us/j/...`
  links are covered; personal links such as `zoom.us/my/name` are not.

Set it up (a Zoom account admin does this):
1. On marketplace.zoom.us, choose Develop, then Build App, then **Server-to-Server OAuth**. Give it a name.
2. Under Scopes, add `cloud_recording:read:list_recording_files:admin`.
   - Also add the scope that lists a meeting's past calls (`meeting:read:list_past_instances:admin`, if Zoom names it so).
     It lets the app find the right call on a link used again and again, such as a recurring meeting or a personal
     meeting room. Without it, a recording is taken only if it is the link's latest call and began near the calendar time.
   - Then activate the app. The admin who creates it needs the role permission to view recording content, so the files
     can be downloaded.
3. Put the app's Account ID, Client ID and Client Secret in `ZOOM_ACCOUNT_ID`, `ZOOM_CLIENT_ID` and `ZOOM_CLIENT_SECRET`.
4. Optional, under Settings, Recording, Advanced cloud recording settings:
   - **Create audio transcript** lets the app put real names on the speakers.
   - **Record an audio only file** makes the download much smaller than the video.

The app looks every 10 minutes after a meeting starts. Notes follow once Zoom has prepared the recording, which
can take from minutes to hours. If no recording appears within 12 hours, the meeting says so in plain words. The app
leaves Zoom's own copy alone, and Zoom's retention settings apply to it.

## 2. Configure

```bash
cp .env.example .env
```

Fill in `.env`. Generate the two secrets:

```bash
python3 -c "import secrets;print(secrets.token_urlsafe(48))"
```

```bash
python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"
```

Set at least: `ENV=production`, `BASE_URL`, `POSTGRES_PASSWORD`, `SECRET_KEY`, `FERNET_KEY`,
`ALLOWED_EMAIL_DOMAINS`, `BOOTSTRAP_ADMINS`, and `TIMEZONE` (your office: it decides which day "by tomorrow" means). The app refuses to start in production if any security setting
is missing or weak.

Then check every key with one free call each. Nothing is bought or sent, and no key is shown:

```bash
.venv/bin/python scripts/check_keys.py
```

**A model on your own GPU.** These settings were tested with Ollama 0.40.22 and Qwen3-32B:
- `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `LLM_EXTRACT`, `LLM_ESCALATE` and `LLM_QA`, as shown in `.env.example`.
- `OPENAI_EXTRA_BODY={"reasoning_effort": "none"}`. Without it Qwen3 thinks first and may write no notes.
- A window of 16384 tokens or more (`OLLAMA_CONTEXT_LENGTH`), with `MAP_REDUCE_THRESHOLD_TOKENS` set to half of it.
- Keep Ollama on `127.0.0.1` or a private network: it has no sign-in.

Measured speed and accuracy are in `bench/results/kaggle/README.md`.

## 3. Start

```bash
docker compose up -d --build
```

```bash
curl -s localhost:8000/healthz
```

The first build downloads the embedding model (about 120 MB) into the image, so workers never download
anything at runtime.

## 4. HTTPS

Put a TLS proxy in front of port 8000. With Caddy, the whole `Caddyfile` is:

```
notes.easystepin.com {
    encode                  # compresses pages and transcripts
    request_body {
        max_size 6MB        # recordings arrive in pieces of 4 MB
    }
    reverse_proxy 127.0.0.1:8000
}
```

Another proxy needs the same limit (nginx allows only 1 MB unless you set `client_max_body_size 6m`).

Only ports 80 and 443 should be open to the internet. Recall.ai must be able to reach `/webhooks/recall`.

## 5. First sign-in and policy

Sign in as a `BOOTSTRAP_ADMINS` user, open **Admin → Policy** and set:

- whether the notetaker joins meetings (never, organiser's choice, or all)
- the consent message
- retention periods
- automatic sharing and external sharing
- PII masking
- company terms: names that get misheard (a small extra charge per hour, only if you list any)
- standard or economy processing

Changes are recorded in the audit log.

## Operations

| Task | How |
|---|---|
| Logs | `docker compose logs -f api worker`. Every AI call logs model, tokens, cost and latency. |
| Cost and health | Admin → Usage and cost: cost per meeting-hour, cache share and success rate. |
| Backups | Nightly `docker compose exec db pg_dump -U esn easystepin_notes \| gzip > backup.sql.gz`, kept off-host. Audio is short-lived (retention), so backing up the database is enough. |
| Upgrade | Back up first, then `git pull && docker compose up -d --build`. Database migrations run on start. A worker finishes the recording in hand before it stops, so this can take up to 10 minutes; uploads wait and go on by themselves. After a crash, the interrupted job is retried within about a minute. |
| Change the schema | Edit `models.py`, then `cd backend && alembic revision --autogenerate -m "what changed"` against a development database. Review and commit the file. |
| More throughput | `docker compose up -d --scale worker=4` |
| Failed meeting | The meeting page shows the reason in plain words; the technical error is in `docker compose logs worker` and in `last_error` of the `jobs` table. The owner can press **Process again**, which reuses the stored transcript, so it costs only the LLM call. **Transcribe again** pays for speech-to-text once more. |

## Scaling beyond one host

- Use managed Postgres 16 with the `vector` extension (Azure Database for PostgreSQL, AWS RDS and Cloud SQL
  all support it), with encryption at rest and point-in-time recovery.
- Replace the audio volume with S3-compatible storage (SSE on, lifecycle rule matching the retention policy).
  File locations come from `worker.storage()`; switching to object storage means changing it plus the
  few places that read or delete files (upload, the audio endpoint, retention, meeting deletion). All API replicas
  need the same storage, as the pieces of one upload can reach different ones.
- Run 2+ API replicas behind the load balancer and add proxy-level rate limits, since the built-in limiter is
  per process. Run as many workers as the meeting load needs; they coordinate through the database.

## Pre-finale checklist

- [ ] A recording of over 100 MB uploaded through the HTTPS proxy (the app refuses requests that don't say how large they are)
- [ ] One real Teams, one Meet and one Zoom call recorded by the bot end to end
- [ ] If `ZOOM_*` is set: one real Zoom meeting recorded to the cloud and fetched end to end (the Zoom calls follow Zoom's docs but have not run against a real account)
- [ ] `python bench/run_bench.py --baseline` on real recordings, with results copied into COST_ANALYSIS.md
- [ ] The same with `--noise 10`, and `UNCLEAR` in `backend/app/main.py` set from the measured `stt_confidence`
- [ ] Hindi-English code-switched recording tested with each STT provider you hold a key for
- [ ] Prices in `backend/app/pricing.py` re-checked against provider pages
- [ ] `docker compose up -d --build` run on the target host (GitHub's checks build the image; a real host is not yet tried)
- [ ] Team members filled in in `docs/CONTRIBUTIONS.md`
