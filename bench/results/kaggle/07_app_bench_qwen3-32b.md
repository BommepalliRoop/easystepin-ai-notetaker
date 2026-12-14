# Benchmark 20261213-091923

STT `fake` · extraction `openai:qwen3:32b-q4_K_M` · escalation `openai:qwen3:32b-q4_K_M` · silence trimming on

| Case | Min | WER | Speaker acc | Action F1 | Owner acc | Due acc | Decision F1 | Dropped (grounding) | LLM in / cache-read / out tok | STT $ | LLM $ | $ / meeting-hour | Time s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| office_move_hinglish.wav | 0.53 | None | None | 1.0 | 1.0 | 1.0 | 1.0 | 0 | 1248 / 0 / 441 | 0.00274 | 0.00000 | 0.312 | 87.6 |
| portal_planning.wav | 2.95 | None | None | 1.0 | 1.0 | 0.667 | 0.5 | 0 | 1005 / 865 / 867 | 0.01532 | 0.00000 | 0.312 | 86.3 |
| release_review.wav | 0.95 | None | None | 1.0 | 1.0 | 0.667 | 0.0 | 0 | 356 / 865 / 633 | 0.00461 | 0.00000 | 0.2922 | 62.0 |
