# Benchmark 20261213-101901

STT `fake` · extraction `openai:qwen3:32b-q4_K_M` · escalation `openai:qwen3:32b-q4_K_M` · silence trimming on

| Case | Min | WER | Speaker acc | Action F1 | Owner acc | Due acc | Decision F1 | Dropped (grounding) | LLM in / cache-read / out tok | STT $ | LLM $ | $ / meeting-hour | Time s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| meeting_005_min.ogg | 5.67 | None | None | 0.8 | 0.0 | 1.0 | 1.0 | 0 | 1308 / 865 / 720 | 0.02951 | 0.00000 | 0.312 | 83.0 |
| meeting_030_min.ogg | 31.17 | None | None | 0.857 | 0.0 | 0.667 | 1.0 | 0 | 7524 / 869 / 1118 | 0.16211 | 0.00000 | 0.312 | 173.4 |
| meeting_060_min.ogg | 61.67 | None | None | 1.0 | 1.0 | 1.0 | 0.857 | 1 | 14654 / 2721 / 2487 | 0.32071 | 0.00000 | 0.312 | 367.5 |
| meeting_180_min.ogg | 182.51 | None | None | 0.952 | 1.0 | 0.9 | 0.615 | 0 | 46059 / 7358 / 6706 | 0.94904 | 0.00000 | 0.312 | 1023.9 |
