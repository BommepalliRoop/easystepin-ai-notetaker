# Benchmark 20261213-141425

STT `fake` · extraction `openai:qwen3:32b-q4_K_M` · escalation `openai:qwen3:32b-q4_K_M` · silence trimming on

| Case | Min | WER | Speaker acc | Action F1 | Owner acc | Due acc | Decision F1 | Dropped (grounding) | LLM in / cache-read / out tok | STT $ | LLM $ | $ / meeting-hour | Time s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| meeting_005_min.ogg | 5.67 | None | None | 1.0 | 1.0 | 1.0 | 1.0 | 0 | 2173 / 0 / 642 | 0.02951 | 0.00000 | 0.312 | 290.9 |
| meeting_030_min.ogg | 31.17 | None | None | 0.889 | 1.0 | 0.75 | 1.0 | 0 | 7524 / 869 / 1102 | 0.16211 | 0.00000 | 0.312 | 170.1 |
| meeting_060_min.ogg | 61.67 | None | None | 1.0 | 1.0 | 1.0 | 0.857 | 0 | 14654 / 2721 / 3095 | 0.32071 | 0.00000 | 0.312 | 423.7 |
| meeting_180_min.ogg | 182.51 | None | None | 1.0 | 1.0 | 1.0 | 0.533 | 2 | 46059 / 7358 / 7788 | 0.94904 | 0.00000 | 0.312 | 1125.2 |
