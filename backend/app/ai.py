"""Provider-independent AI gateway.

Every LLM / embedding call in the product goes through `complete()` / `embed()` so that:
  * the provider is a config string ("anthropic:claude-haiku-5-5", "openai:gpt-...", "fake:fake"),
  * the static system prompt is always a cached prefix (Anthropic prompt caching; OpenAI caches automatically),
  * identical requests are answered from a local exact-match cache at $0,
  * token usage (input / cache-read / cache-write / output), latency and cost are written to `ai_usage`.
"""
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

from . import pricing
from .config import settings
from .models import AIUsage, LLMCache

log = logging.getLogger(__name__)


class LLMError(Exception):
    pass


@dataclass
class LLMResult:
    text: str
    data: dict | None
    model: str
    input_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost: float = 0.0
    local_cache_hit: bool = False


# Tests (and offline demos) install a function(system, user, schema) -> dict | str here.
fake_responder: Callable[[str, str, dict | None], dict | str] = lambda s, u, sc: {}


@lru_cache
def _anthropic():
    import anthropic
    # None -> the SDK falls back to the ANTHROPIC_API_KEY env var or `ant auth login` credentials.
    return anthropic.Anthropic(api_key=settings().anthropic_api_key or None, max_retries=3)


@lru_cache
def _openai():
    import openai
    s = settings()
    return openai.OpenAI(api_key=s.openai_api_key or None, base_url=s.openai_base_url, max_retries=3)


def _call_anthropic(model, system, user, schema, max_tokens, context, effort, cache_prompt=True):
    import anthropic
    content = [{"type": "text", "text": user}]
    cc = {"cache_control": {"type": "ephemeral"}} if cache_prompt else {}
    if context:  # large stable context (a transcript) as its own cached block, before the varying question
        content.insert(0, {"type": "text", "text": context, **cc})
    kwargs = dict(
        model=model,
        max_tokens=max_tokens,
        # Static instructions first and marked cacheable: byte-identical across meetings.
        system=[{"type": "text", "text": system, **cc}],
        messages=[{"role": "user", "content": content}],
    )
    output_config = {"effort": effort}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    kwargs["output_config"] = output_config
    try:
        r = _anthropic().messages.create(**kwargs)
    except anthropic.APIStatusError as e:
        raise LLMError(f"anthropic {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError(f"anthropic connection: {e}") from e
    if r.stop_reason == "refusal":
        raise LLMError("model refused")
    if r.stop_reason == "max_tokens":
        raise LLMError("output truncated (max_tokens)")
    text = next((b.text for b in r.content if b.type == "text"), "")
    u = r.usage
    return text, dict(input_tokens=u.input_tokens, cache_read=u.cache_read_input_tokens or 0,
                      cache_write=u.cache_creation_input_tokens or 0, output_tokens=u.output_tokens)


def _call_openai(model, system, user, schema, max_tokens):
    kwargs = dict(model=model, max_tokens=max_tokens,
                  messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    if schema:
        kwargs["response_format"] = {"type": "json_schema",
                                     "json_schema": {"name": "result", "schema": schema, "strict": True}}
    try:
        r = _openai().chat.completions.create(**kwargs)
    except Exception as e:  # openai SDK error classes vary by server; surface the message
        raise LLMError(f"openai-compatible: {e}") from e
    choice = r.choices[0]
    if choice.finish_reason == "length":
        raise LLMError("output truncated (max_tokens)")
    u = r.usage
    cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
    return choice.message.content or "", dict(input_tokens=u.prompt_tokens - cached, cache_read=cached,
                                              cache_write=0, output_tokens=u.completion_tokens)


def _call_fake(system, user, schema):
    out = fake_responder(system, user, schema)
    text = out if isinstance(out, str) else json.dumps(out)
    return text, dict(input_tokens=(len(system) + len(user)) // 4, cache_read=0, cache_write=0,
                      output_tokens=len(text) // 4)


def record(db, task: str, provider: str, model: str, *, org_id=None, meeting_id=None, cost=0.0, **fields):
    if "cache_read" in fields:
        fields["cache_read_tokens"] = fields.pop("cache_read")
    if "cache_write" in fields:
        fields["cache_write_tokens"] = fields.pop("cache_write")
    db.add(AIUsage(task=task, provider=provider, model=model, org_id=org_id, meeting_id=meeting_id,
                   cost_usd=round(cost, 6), **fields))


def complete(db, task: str, model_key: str, system: str, user: str, *, schema: dict | None = None,
             max_tokens: int = 8000, context: str | None = None, effort: str = "low",
             org_id=None, meeting_id=None, use_cache: bool = True, cache_prompt: bool = True) -> LLMResult:
    provider, model = model_key.split(":", 1)
    key = hashlib.sha256(json.dumps([model_key, system, context, user, schema, max_tokens, effort],
                                    sort_keys=True).encode()).hexdigest()
    if use_cache and (hit := db.get(LLMCache, key)):
        record(db, task, provider, model, org_id=org_id, meeting_id=meeting_id, local_cache_hit=True)
        text = hit.response["text"]
        return LLMResult(text=text, data=json.loads(text) if schema else None, model=model_key,
                         local_cache_hit=True)

    db.commit()  # gives the connection back: an answer can take a minute, and the pool is shared by everyone
    t0 = time.monotonic()
    if provider == "anthropic":
        text, usage = _call_anthropic(model, system, user, schema, max_tokens, context, effort, cache_prompt)
    elif provider == "openai":
        text, usage = _call_openai(model, system, (context + "\n\n" if context else "") + user, schema, max_tokens)
    elif provider == "fake":
        text, usage = _call_fake(system, (context + "\n\n" if context else "") + user, schema)
    else:
        raise LLMError(f"unknown provider {provider}")
    latency = int((time.monotonic() - t0) * 1000)

    data = None
    if schema:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"invalid JSON from {model_key}: {e}") from e
    cost = pricing.llm_cost(model_key, usage["input_tokens"], usage["output_tokens"],
                            usage["cache_read"], usage["cache_write"])
    record(db, task, provider, model, org_id=org_id, meeting_id=meeting_id, cost=cost, latency_ms=latency,
           **usage)
    if use_cache:
        db.merge(LLMCache(key=key, meeting_id=meeting_id, response={"text": text}))
    db.commit()  # it is paid for, so a later failure must not undo the bill or the saved answer
    log.info("llm task=%s model=%s in=%s cr=%s cw=%s out=%s cost=%.5f ms=%s", task, model_key,
             usage["input_tokens"], usage["cache_read"], usage["cache_write"], usage["output_tokens"], cost, latency)
    return LLMResult(text=text, data=data, model=model_key, latency_ms=latency, cost=cost, **usage)


# ---------------------------------------------------------------- Anthropic Message Batches (50% off)

def batch_submit(requests: list[dict]) -> str:
    """requests: [{"custom_id", "model_key", "system", "user", "schema", "max_tokens"}] -> batch id."""
    reqs = []
    for r in requests:
        _, model = r["model_key"].split(":", 1)
        reqs.append({"custom_id": r["custom_id"], "params": {
            "model": model, "max_tokens": r.get("max_tokens", 8000),
            "system": [{"type": "text", "text": r["system"], "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": r["user"]}],
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": r["schema"]}},
        }})
    return _anthropic().messages.batches.create(requests=reqs).id


def batch_results(db, batch_id: str, model_key: str, task: str, org_id=None, meeting_id=None) -> dict | None:
    """None while running; else {custom_id: parsed JSON or None on error}. Records usage at batch prices."""
    c = _anthropic()
    if c.messages.batches.retrieve(batch_id).processing_status != "ended":
        return None
    out = {}
    provider, model = model_key.split(":", 1)
    for res in c.messages.batches.results(batch_id):
        if res.result.type != "succeeded":
            out[res.custom_id] = None
            continue
        msg = res.result.message
        u = msg.usage
        usage = dict(input_tokens=u.input_tokens, cache_read=u.cache_read_input_tokens or 0,
                     cache_write=u.cache_creation_input_tokens or 0, output_tokens=u.output_tokens)
        cost = pricing.llm_cost(model_key, usage["input_tokens"], usage["output_tokens"], usage["cache_read"],
                                usage["cache_write"], batch=True)
        record(db, task, provider, model, org_id=org_id, meeting_id=meeting_id, cost=cost, batch=True, **usage)
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            out[res.custom_id] = json.loads(text) if msg.stop_reason == "end_turn" else None
        except json.JSONDecodeError:
            out[res.custom_id] = None
    return out


# ---------------------------------------------------------------- local embeddings ($0 per call)

@lru_cache
def _embedder():
    from fastembed import TextEmbedding
    return TextEmbedding(settings().embed_model)


def _fake_vec(t: str) -> list[float]:
    """Deterministic bag-of-words hashing vector: lets tests exercise real vector search offline."""
    import math
    import re
    from .models import EMBED_DIM
    v = [0.0] * EMBED_DIM
    for w in re.findall(r"\w+", t.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % EMBED_DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    if settings().embed_model == "fake":
        return [_fake_vec(t) for t in texts]
    return [v.tolist() for v in _embedder().embed(texts)]
