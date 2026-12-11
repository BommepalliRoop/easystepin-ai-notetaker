"""Unit prices used to cost every AI call. USD. Checked 2026-12-08 - re-verify before quoting.

Sources:
  Anthropic  - Claude API skill model table (cached 2026-11-03); cache read ~0.1x input
               (0.05x on Sonnet/Opus 5.5), 5-min cache write 1.25x, Batch API 50% off.
  Deepgram   - deepgram.com/pricing (Nova-3 multilingual pre-recorded $0.0052/min, diarization included,
               key terms +$0.0013/min;
               no separate rate shown for mip_opt_out. Checked 2026-12-11).
  AssemblyAI - assemblyai.com/pricing (AssemblyAI-STT-3.7 $0.21/h, Universal-2 $0.15/h, diarization +$0.02/h,
               key terms +$0.05/h. Checked 2026-12-11).
  Sarvam     - docs.sarvam.ai pricing (batch with speakers Rs 0.59/min, GST excluded; its FAQ adds 10% of the Rs 0.49 base
               rate for detecting the language, which the pricing page doesn't mention). Checked 2026-12-11 at
               Rs 92.78 to the dollar (frankfurter.dev, 2026-12-10).
  Groq       - groq.com/pricing (whisper-large-v3-turbo $0.04/h, 10 s minimum per request).
  OpenAI     - developers.openai.com/api/docs/pricing (gpt-4o-mini-transcribe $0.003/min).
  Recall.ai  - recall.ai/pricing ($0.50 per recording hour, pay-as-you-go 2026).
Models missing here are costed at $0 and flagged `unpriced` in logs - add them before benchmarking.
"""
import logging

log = logging.getLogger(__name__)

# $ per 1M tokens: input, output, cache_read, cache_write. "long" = rates above long_from prompt tokens.
LLM = {
    "anthropic:claude-haiku-5-5": dict(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125,
                                       long_from=100_000, long_input=0.50, long_output=2.50),
    "anthropic:claude-sonnet-5-5": dict(input=2.00, output=10.00, cache_read=0.10, cache_write=2.50),
    "anthropic:claude-opus-5-5": dict(input=4.00, output=20.00, cache_read=0.20, cache_write=5.00),
    "anthropic:claude-haiku-4-5": dict(input=1.00, output=5.00, cache_read=0.10, cache_write=1.25),
    "fake:fake": dict(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125),
}

INR_PER_USD = 92.78

# $ per audio minute.
STT = {
    "deepgram:nova-3": 0.0052,
    "assemblyai:assemblyai-stt-3-7": (0.21 + 0.02) / 60,
    "assemblyai:universal-2": (0.15 + 0.02) / 60,
    "deepgram:nova-3+terms": 0.0052 + 0.0013,  # +terms: the organisation has a list of company terms
    "assemblyai:assemblyai-stt-3-7+terms": (0.21 + 0.02 + 0.05) / 60,
    "assemblyai:universal-2+terms": (0.15 + 0.02 + 0.05) / 60,
    "sarvam:saaras:v4": 0.59 / INR_PER_USD,
    "sarvam:saaras:v4+detect": (0.59 + 0.049) / INR_PER_USD,
    "openai_compat:whisper-large-v3-turbo": 0.04 / 60,
    "openai_compat:gpt-4o-mini-transcribe": 0.003,
    "fake:fake": 0.0052,
}

BOT_PER_HOUR = {"recall": 0.50}
BATCH_DISCOUNT = 0.5


def llm_cost(key: str, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0,
             batch: bool = False) -> float:
    p = LLM.get(key)
    if not p:
        log.warning("unpriced model %s", key)
        return 0.0
    prompt_total = input_tokens + cache_read + cache_write
    long = "long_from" in p and prompt_total > p["long_from"]
    inp, out = (p["long_input"], p["long_output"]) if long else (p["input"], p["output"])
    scale = inp / p["input"]  # long-context tier scales cache rates the same way
    cost = (input_tokens * inp + output_tokens * out
            + cache_read * p["cache_read"] * scale + cache_write * p["cache_write"] * scale) / 1e6
    return cost * (BATCH_DISCOUNT if batch else 1)


def stt_cost(key: str, seconds: float) -> float:
    rate = STT.get(key)
    if rate is None:
        log.warning("unpriced stt %s", key)
        return 0.0
    if key.startswith("openai_compat:"):
        seconds = max(seconds, 10)  # Groq bills a 10 s minimum per request
    return rate * seconds / 60


if __name__ == "__main__":
    assert abs(llm_cost("anthropic:claude-haiku-5-5", 100_000, 0) - 0.01) < 1e-9
    assert abs(llm_cost("anthropic:claude-haiku-5-5", 0, 0, cache_read=100_000) - 0.001) < 1e-9
    assert abs(llm_cost("anthropic:claude-haiku-5-5", 200_000, 0) - 0.10) < 1e-9  # long tier: 0.2M * $0.50
    assert abs(llm_cost("anthropic:claude-sonnet-5-5", 1_000_000, 1_000_000, batch=True) - 6.0) < 1e-9
    assert abs(stt_cost("deepgram:nova-3", 3600) - 0.312) < 1e-9
    print("pricing ok")
