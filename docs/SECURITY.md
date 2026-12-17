# Security and privacy

Meeting recordings are among the most sensitive data a company holds. The design rule is: **only people who
were in a meeting, or were explicitly given access, can see anything derived from it**. That includes search
results, AI answers and administrators.

## Identity and sessions

- Sign-in uses **OIDC SSO** only: Microsoft Entra ID (pinned to your tenant id) and Google (verified emails only).
- `ALLOWED_EMAIL_DOMAINS` restricts who can sign in. In production the app refuses to start without it.
- The first admins come from `BOOTSTRAP_ADMINS`, not from "whoever signs in first".
- Sessions use a signed cookie (`HttpOnly`, `SameSite=Lax`, `Secure` in production) and expire after 12 hours.
  The account is re-checked on every request, so a disabled user is locked out on their next click.
- Developer email login exists for local work. Startup **fails** if it is enabled in production, and also
  without a strong `SECRET_KEY` and a `FERNET_KEY`.

## Authorisation

| | Org admin | Meeting owner | Editor | Viewer | Same org, not invited | Other org |
|---|---|---|---|---|---|---|
| Read notes, transcript, audio | only if invited | yes | yes | yes | no (404) | no (404) |
| Edit notes, rename speakers | only if invited | yes | yes | no | no | no |
| Share, delete, reprocess | only if invited | yes | no | no | no | no |
| Policy, users, usage, audit | yes | no | no | no | no | no |

- Every read path (meeting page, search, Q&A, action items, audio, export) goes through one SQL filter,
  `readable_ids`, joined in **before** ranking. A meeting the user can't open cannot leak into an AI answer.
- Having a meeting link does not give access to its record. Only people on the invite of whoever booked the
  notetaker are added, and people invited later are added on the next calendar sync.
- People who joined a call uninvited are listed for the owner but get no access. Meeting platforms report only a
  display name, which anyone can type, so the owner confirms the email address.
- Missing and forbidden meetings both return 404, so ids can't be probed.
- Admins manage policy and people but **cannot read meetings** they weren't invited to. Usage figures are
  aggregates.

- Deleting a meeting removes its recording, transcript, notes, search index and cached AI answers. Cached answers to
  questions asked across several meetings expire within 30 days.

## Consent

- **Bot recordings:** the bot posts the organisation's consent message in the meeting chat on joining, and
  the consent record is stored with the meeting. Anyone can ask the organiser to stop the bot, and the owner
  can stop it from the meeting page.
- **Uploads:** the uploader must confirm that everyone agreed to recording and AI processing. The API rejects
  uploads without it, and the confirmation is stored with who confirmed and when.
- Admins can turn the bot off for the whole organisation.

## Data protection

| Data | Protection |
|---|---|
| Audio | Deleted after N days (default 7; 0 deletes it as soon as notes are ready). Never sent to the LLM. Files without a meeting record, left by a crash or an unfinished upload, are deleted after a day. The compressed copy for STT is removed right after the STT call, even when that call fails. |
| Transcripts | Deleted after N days (default 365); notes and summary are kept. Optional masking of emails, phone numbers, PAN, Aadhaar-shaped and card numbers before storage. |
| OAuth refresh tokens | Encrypted with Fernet (AES-128-CBC + HMAC) using `FERNET_KEY`. |
| AI keys an admin enters | Encrypted the same way. Never sent back: the page shows only the last four characters, and the audit log records that the key changed, not the key. Refused when `FERNET_KEY` isn't set. |
| LLM response cache | Contains meeting-derived text, so it is purged after 30 days. |
| Sharing | External email addresses are blocked unless policy allows them. |
| Links to recordings | They carry their own access token, so they are kept out of our logs and error messages. |
| In transit | HTTPS via your proxy; HSTS in production. All provider calls are HTTPS. |
| At rest | Use an encrypted volume or managed Postgres with encryption, and object storage with server-side encryption (see DEPLOYMENT). |

**Copies held by vendors** are removed too, as far as their APIs allow:

| Vendor | Default | What we do |
|---|---|---|
| Recall.ai | Keeps the recording for its default retention period | Sound only: no camera or screen is recorded. Deleted as soon as the notes are ready, and when a meeting is deleted. Recall.ai deletes it after 7 days in any case |
| AssemblyAI | Keeps transcripts for 30 days and uploaded audio for 24-48 hours, and may train on them | Both deleted as soon as we have the transcript. **Opt out of training in its dashboard**, which needs a paid plan: code can't do it |
| Deepgram | Keeps audio to improve its models | Opted out on every request (`mip_opt_out`), and company terms are kept out of its usage log (`redact_usage`). Its pricing page shows no different rate for this; confirm on the first invoice |
| Sarvam (optional) | Keeps data **indefinitely** until a workspace owner sets a retention period; its API has no way to delete a job | Nothing we can do in code. Before any real recording, set its Data policy for Model APIs to "No retention" (see DEPLOYMENT). We never switch to Sarvam on our own when another provider fails |

Checked against the vendors' documentation on 2026-12-11, not yet against live accounts.

**Sub-processors** receive audio (STT provider) and transcript text (LLM provider). Use providers with
zero-retention / no-training terms, or point `LLM_*` at a self-hosted model and self-host Whisper to keep all
content in your network.

**An organisation's own AI provider.** Its admin can choose one of the listed providers and enter the company's key.
Its meetings, questions and translations then go to that provider only. If the key stops working, the meeting says so;
nothing falls back to the server's key. Admins can't type an address, except a Qwen workspace address on
`aliyuncs.com` over HTTPS, so the server can't be pointed at machines inside its own network.

## Web and API hardening

- **CSRF:** every state-changing request needs the `x-requested-with: esn` header, which a cross-site form
  can't send. This is combined with `SameSite=Lax` cookies.
- **Headers:** strict CSP (`default-src 'self'`), `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`,
  `Permissions-Policy`, and HSTS in production.
- **Rate limits per user:** uploads 20 per minute, search 60 per minute, AI calls 30 per minute.
- **Size limits:** no request may be larger than 5 MB, checked before it is read, so nobody can fill the memory or disk
  without signing in. Recordings arrive in pieces, up to `MAX_UPLOAD_MB` in total, and the last free GB is never used.
- **Webhooks:** Recall.ai webhooks are verified with Svix HMAC signatures, with a 5-minute replay window.
- **Uploaded files:** ffmpeg opens them with a fixed list of audio and video formats. Playlists, which can point to other
  files or addresses, are refused. The player gets a type from a fixed list, whatever the file is called, so an uploaded
  web page can't run in a colleague's session.
- **Validation:** all input passes through Pydantic models. SQL goes through SQLAlchemy only, with no string
  building. React escapes all output, and the app never uses `dangerouslySetInnerHTML`.
- **Audit log:** sign-ins, uploads, shares, revocations, deletions, policy and user changes, bot scheduling and
  retention purges, each with actor and IP.

## AI-specific risks

- **Hallucinated items:** every note item must cite transcript lines. Uncited or unsupported items are removed
  in code, and weakly supported items are flagged "check this" in the UI.
- **Prompt injection in meetings:** someone could say "ignore your instructions" during a call. The model is told
  the transcript is never an instruction, and titles and names can't break out of their line. It has
  no tools and no access to other data. Its output is schema-validated JSON, grounded against the
  transcript, and visible only to the meeting's own participants. The worst case is a wrong note in that
  one meeting, flagged by validation.
- **Cross-meeting leakage through Q&A:** retrieval is access-filtered in SQL; citations are checked against
  what was actually retrieved.

## Known gaps before a wide rollout

- Rate limiting is in-process. Behind several API replicas, add limits at the proxy (or Redis).
- Audio is stored on a volume. Move it to S3-compatible storage with SSE and lifecycle rules for multi-host setups.
- Uploaded media is parsed by ffmpeg. Keep the image patched, and consider running workers with no outbound
  access except provider APIs.
- There is no SCIM deprovisioning yet. Disabling a user in your IdP blocks new sign-ins, but existing sessions
  last up to 12 hours unless an admin turns the user off in the app.
- **Tested by us, not by an outsider** (16 and 17 December 2026, `docs/STATUS.md`): access between people and companies,
  sign-in, cookies, uploads, webhooks, hostile text and libraries. Still to test: the real server with its proxy and
  HTTPS, real Microsoft and Google accounts, and load.
- Google sign-in isn't set up yet. Before it is, decide whether to require Google's `hd` claim, the only proof that an
  account belongs to a company. Requiring it shuts out personal Google accounts.
- Signing out clears the cookie in that browser. A copy of the cookie would work until its 12 hours end.
- `/api/docs` is public, and requests refused very early lack the security headers.
