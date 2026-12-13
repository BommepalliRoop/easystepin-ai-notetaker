# Qwen3-32B on Kaggle (Ollama, 2× T4): first measurements, 2026-12-13

These are runs of the app's real notes request against a self-hosted model. The app itself did not run in Kaggle yet:
the request (the app's instructions, schema and limits) was built on a laptop from the app's code and sent from the
notebook's console to Ollama. The replies were scored on the laptop with the app's own checks (`notes.validate`).
All meeting data is made up.

## Setup found (not changed)

| | |
|---|---|
| Ollama | 0.40.22, running, `127.0.0.1:11434` only (not exposed) |
| Settings | `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MODELS=/tmp/ollama_models`, `CUDA_VISIBLE_DEVICES=0,1` |
| Model | `qwen3:32b-q4_K_M`, 20,201,253,829 bytes (18.8 GiB), 100% on GPU when loaded. Trained window 40,960 tokens |
| GPUs | 2× Tesla T4, 15,360 MiB each. Loaded with a 4,096 window: 10,387 + 10,337 MiB used, about 9.7 GiB free |
| Keep-alive | Ollama unloads the model after 5 idle minutes; the next call loads it again |

The model sits in `/tmp`, which goes when the Kaggle session stops. The next session will need to download it again.

## Runs

The test meeting has 4 lines and is held on Wednesday 9 December 2026:
1. Roop: "We need to complete the dashboard by Friday."
2. Ravi: "I will complete the backend APIs by Thursday."
3. Priya: "I will test the application on Friday."
4. Roop: "We agreed to release on Monday."

| # | Request | Wall time | Prompt / cached tokens | Output tokens | Thursday, Friday became | Owners | Made-up open question |
|---|---|---|---|---|---|---|---|
| 01 | `/v1`, model not loaded | 77.2 s | 1,006 / 0 | 468 | 12-08, 12-09 | right | yes |
| 02 | `/v1`, again | 37.7 s | 1,006 / 1,005 | 419 | 12-08, 12-09 | right | no |
| 03 | `/api/chat`, `think: false` | 40.9 s | 1,006 / (cached) | 452 | 12-15, 12-16 | right | yes |
| 04 | `/v1` without `reasoning_effort`, `max_tokens` 200 | 19.9 s | 1,000 / 994 | 200, all thinking | (no notes written) | | |
| 05 | `/v1` with 400 more lines, `max_tokens` 30 | 7.8 s | **2,050** of about 9,480 sent | 30 | | | |

The right dates are 12-10 and 12-11.

"Owners right" means:
- Ravi owns the APIs and Priya owns the testing.
- Roop's "we need" line has no owner. The app's prompt keeps only tasks someone took on, so the model listed it as a key point.

Ollama's own timings for run 03:
- Generation: 452 tokens in 40.79 s, **11.08 tokens/s** (your own test gave 11.39).
- Model load: 1.3 ms, because it was already loaded.
- Reading the prompt: 0.11 s, because the prompt was already cached. Cold reading speed is not measured yet.

## What this shows

1. **The integration works** with these settings and the code changes made alongside these results:
   - `OPENAI_BASE_URL=http://127.0.0.1:11434/v1`
   - `LLM_*=openai:qwen3:32b-q4_K_M`
   - `OPENAI_EXTRA_BODY={"reasoning_effort": "none"}`

   Ollama accepted the strict JSON schema and returned valid notes. It also returned usage counts, cache hits included, and honoured `max_tokens` (run 04 stopped at exactly 200).
2. **Thinking must be switched off.** Without `reasoning_effort: "none"`, Qwen3 spent all 200 tokens thinking and wrote no notes (run 04). With it, no reasoning came back (runs 01–03). At 11 tokens/s, thinking would add minutes to every meeting.
3. **Every date was wrong: 6 of 6.** "Thursday" and "Friday" never landed on a Thursday or a Friday, and two were earlier than the meeting itself, so the tasks would show as overdue at once. The app's checks let all six through.
   - **Fixed:** a deadline said as a weekday now has to fall on that weekday. A bare "Friday" moves to the first Friday after the meeting. "Next Friday" and other longer phrases keep no date and show the words as said.
   - Only English day names are covered so far.
4. **The made-up owner from your first test did not come back** in 3 runs with the app's prompt. The rule that stops it (a line saying "we" makes nobody the owner) is proven by a unit test only.
5. **Made-up open questions came up in 2 runs of 3**, for example "What is the exact release time on Monday?". They share enough words with the cited line to pass the app's support check. Not fixed yet.
6. **Ollama cuts a prompt that is too long for its window, without an error** (run 05).
   - Only 2,050 of about 9,480 tokens were read, and the app's instructions at the start were lost.
   - The reply still looked like normal notes, so a long meeting would get notes from its last few minutes with no warning.
   - **Fixed, for a server of your own:** when it reports reading under half of what was sent (by bytes ÷ 4), the call fails with what to change.
   - Commercial services refuse an over-long prompt with an error. Some count Indic scripts in far fewer tokens, so they are not checked.
   - A smaller cut still gets through. The window setting below is what prevents it.
7. **Speed:**
   - A short meeting's notes take about 40 s once the model is loaded.
   - The first call after loading took 77 s.
   - Nearly all of the time is writing output, at 11 tokens/s. Notes for a long meeting (1,500+ output tokens) need over 2 minutes of writing alone.
8. **Qwen3 needs far more tokens than the app planned for, above all for Telugu** (run 06). Same 3 KB of meeting lines:

   | | Telugu | Hindi | Hinglish | English |
   |---|---|---|---|---|
   | Qwen3 tokens | 1,838 | 1,371 | 1,323 | 1,190 |
   | The app's plan (bytes ÷ 4) | 755 | 771 | 755 | 760 |

   - The app splits long meetings with that plan, so a Telugu meeting could overflow the window even at the setting it recommends.
   - **Fixed:** text outside ASCII is now planned at 0.7 tokens a byte, above the 0.65 measured for Telugu. A unit test holds the measured texts.
   - English stays at bytes ÷ 4: the app's English instructions matched it (1,006 counted, 995 planned).
   - English meeting lines still cost Qwen up to 1.6×, because it splits numbers into single digits. Half the window leaves room for that only with a window of 16,384 or more.

## Memory

The model reports 64 layers, 8 key-value heads and key/value size 128 (`/api/show`). At f16 that is 256 KiB of cache per
token of window.

At 4,096 the two GPUs held 20.2 GiB in all (measured):
- That is 1.4 GiB above the 18.8 GiB of weights: the 1 GiB of cache plus working buffers.
- Larger windows are projected from that measured figure.

| Window | Cache | In use on 2× T4 (15 GiB each) |
|---|---|---|
| 4,096 | 1 GiB | 20.2 GiB, measured |
| 8,192 | 2 GiB | about 21.2 GiB |
| 16,384 | 4 GiB | about 23.2 GiB |
| 32,768 | 8 GiB | about 27.2 GiB, 13.6 per GPU: tight. `OLLAMA_FLASH_ATTENTION=1` with `OLLAMA_KV_CACHE_TYPE=q8_0` halves the cache |

After raising the window, check that `ollama ps` still shows 100% GPU. Any part on the CPU drops speed far below 11 tokens/s.

## Not done yet

- Running the app itself, or `bench/run_bench.py`, inside Kaggle. Kaggle needs this branch's code, and it isn't on GitHub.
- A larger window. Restarting Ollama with `OLLAMA_CONTEXT_LENGTH=16384` changes your running setup, so that is your call.
- The rest of the requested benchmarks:
  - Notes for Telugu, Hindi and mixed-language meetings. Only their token counts are measured.
  - Meetings of 5 to 180 minutes.
  - 8K to 32K windows.
  - 2 to 8 requests at once.
  - Other model sizes.
  - Cost comparison.

## Files

- `01`–`05_*.json`: each run as received, with its timing.
- `06_tokens_per_language.json`: the texts, counts and model figures behind finding 8 and the memory table.
