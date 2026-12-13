# Benchmark 20261213-095115

STT `fake` · extraction `openai:qwen3:32b-q4_K_M` · escalation `openai:qwen3:32b-q4_K_M` · silence trimming on

| Case | Min | WER | Speaker acc | Action F1 | Owner acc | Due acc | Decision F1 | Dropped (grounding) | LLM in / cache-read / out tok | STT $ | LLM $ | $ / meeting-hour | Time s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| hindi.ogg | 1.31 | None | None | 0.333 | 1.0 | 1.0 | 0.0 | 0 | 1726 / 0 / 733 | 0.00680 | 0.00000 | 0.312 | 127.6 |
| telugu.ogg | 1.31 | None | None | 1.0 | 1.0 | 1.0 | 0.0 | 0 | 1375 / 865 / 682 | 0.00680 | 0.00000 | 0.312 | 70.7 |
| telugu_english.ogg | 1.31 | None | None | 0.667 | 1.0 | 1.0 | 0.667 | 0 | 689 / 865 / 644 | 0.00680 | 0.00000 | 0.312 | 66.0 |
