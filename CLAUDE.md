# EasyStepIn Notes: notes for Claude

An AI meeting notetaker (FastAPI + Postgres/pgvector backend in `backend/`, React/Vite web app in `web/`). See
`README.md` for what it does, and **`docs/STATUS.md` for where the work stands**: the self-hosted Qwen3-32B on Kaggle,
the benchmark results, what is still wrong, the branches (all merged into `main`) and the next steps.

## Commands

- Tests, from the project root: `.venv/bin/python -m pytest -q`
- Whole-app checks in a real browser, and API attacks: `scripts/qa/README.md`
- Benchmark harness and results: `bench/`, results in `bench/results/kaggle/README.md`

## Working rules

- Commit or push only when asked. **Push commits together, not one by one**: CI runs on pull requests and on pushes
  to `main`, and the free GitHub Actions minutes are limited.
- Stage files by name; never `git add -A`. Never commit `.env`. `docs/superpowers/` holds the plans and the
  12 December review of the app.
- `.env` is not in git. It holds real keys and `ENV=production`: don't edit it for local tests, use separate settings.
- Keep changes small: the shortest diff that works, plus one runnable check (a test in `backend/tests/test_units.py`).
- Write for people in plain words: what changed, what was measured, what is still wrong.

## Kaggle GPU rules (from the owner's instructions)

- Use made-up meeting data only (`bench/make_text_cases.py`), never confidential meetings.
- Never expose Ollama, or anything else, as a public endpoint without authentication. Ollama listens on
  `127.0.0.1` inside the notebook only. A remote connection needs a secure, authenticated design, approved first.
- No paid APIs, paid infrastructure or purchases without the owner's explicit approval.
- Reuse the running session and the downloaded model; don't reinstall Ollama or download the model again unless the
  session or files are gone. Don't switch accelerators.
- Save benchmark results before stopping a session, and stop the GPU session when testing is done.
- Never make up results. If something couldn't be run, say so and give the notebook cells to run instead.
