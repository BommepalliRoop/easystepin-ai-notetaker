"""Provider-independent AI gateway.

Every LLM / embedding call in the product goes through `complete()` / `embed()` so that:
  * the provider is a config string ("anthropic:claude-haiku-5-5", "deepseek:deepseek-flash", "fake:fake"): Claude,
    or any service in PROVIDERS, with the server's key or an organisation's own (Admin, AI provider),
  * the static system prompt is always a cached prefix (Anthropic prompt caching; the others cache automatically),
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

from cryptography.fernet import InvalidToken

from . import pricing, security
from .config import settings
from .models import AIUsage, LLMCache, Org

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


# Services that take OpenAI's request format, by the name used in settings ("deepseek:deepseek-flash").
# tokens: what the output limit is called. json="object": takes plain JSON, not a schema. hosts: the only place an
# admin may point one instead of url (a Qwen address can carry the customer's workspace). From each provider's API
# docs, read 2026-12-13.
PROVIDERS = {
    "openai": dict(name="OpenAI (GPT)", url="https://api.openai.com/v1"),
    "gemini": dict(name="Google Gemini", url="https://generativelanguage.googleapis.com/v1beta/openai/"),
    "deepseek": dict(name="DeepSeek", url="https://api.deepseek.com", json="object"),
    "qwen": dict(name="Alibaba Qwen", url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1", hosts=".aliyuncs.com"),
    "mistral": dict(name="Mistral", url="https://api.mistral.ai/v1"),
    "groq": dict(name="Groq", url="https://api.groq.com/openai/v1"),
    "openrouter": dict(name="OpenRouter", url="https://openrouter.ai/api/v1"),
    "own": dict(name="Self-hosted server", url=""),  # one of OWN_AI_SERVERS, picked by an admin
}
NAMES = {"anthropic": "Anthropic (Claude)"} | {k: v["name"] for k, v in PROVIDERS.items()}


def own_servers() -> list[str]:
    """OWN_AI_SERVERS, the only addresses an admin may pick for "own": any address would let an admin make this server
    call machines inside its network."""
    return [u.strip().rstrip("/") for u in settings().own_ai_servers.split(",") if u.strip()]


@lru_cache
def _anthropic(key: str = ""):
    import anthropic
    # No key: the SDK falls back to the ANTHROPIC_API_KEY env var or `ant auth login` credentials.
    return anthropic.Anthropic(api_key=key or None, max_retries=3)


@lru_cache
def _openai(url: str, key: str):
    import openai
    return openai.OpenAI(api_key=key, base_url=url, max_retries=3)


def models(db, org_id) -> dict[str, str]:
    """provider:model for each job. An organisation that set its own provider gets it for every job, so its
    transcripts go to no other; the rest get the server's settings."""
    own = (db.get(Org, org_id, populate_existing=True).ai if org_id else None) or {}  # an admin may just have changed it
    if own:
        p, m = own["provider"], own["model"]
        return {"extract": f"{p}:{m}", "escalate": f"{p}:{own.get('strong_model') or m}", "qa": f"{p}:{m}"}
    s = settings()
    return {"extract": s.llm_extract, "escalate": s.llm_escalate, "qa": s.llm_qa}


def _creds(db, provider: str, org_id) -> tuple[str, str]:
    """(key, address): the organisation's own when it chose this provider, else the server's."""
    own = (db.get(Org, org_id, populate_existing=True).ai if org_id else None) or {}
    url = PROVIDERS.get(provider, {}).get("url", "")
    if own.get("provider") == provider:
        if provider == "own" and own.get("url", "").rstrip("/") not in own_servers():  # taken off the list since
            raise LLMError("This organisation's self-hosted server is no longer in the server's OWN_AI_SERVERS. "
                           "An admin must pick another under Admin, AI provider.")
        try:
            key = security.decrypt(own["key"])
        except InvalidToken:
            key = None
        if not key:
            raise LLMError(f"The organisation's {NAMES[provider]} key can't be read since the server's FERNET_KEY "
                           "changed. An admin must enter it again under Admin, AI provider.")
        return key, own.get("url") or url
    if own:  # never the server's key for an organisation with its own
        raise LLMError(f"This organisation uses its own {NAMES[own['provider']]}, not {NAMES.get(provider, provider)}")
    s = settings()
    key = getattr(s, f"{provider}_api_key", "")
    if not key and provider != "anthropic":
        raise LLMError(f"No API key for {NAMES.get(provider, provider)}: set {provider.upper()}_API_KEY on the server")
    return key, getattr(s, f"{provider}_base_url", "") or url


def _call_anthropic(client, model, system, user, schema, max_tokens, context, effort, cache_prompt=True):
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
        r = client.messages.create(**kwargs)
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


PLAIN_JSON = "\n\nReply with one JSON object and nothing else. It must match this JSON Schema:\n"
_plain: set[tuple[str, str]] = set()  # (provider, model) that refused a schema: asked for plain JSON from then on


def _call_openai(client, provider, model, system, user, schema, max_tokens):
    """Services differ in two ways that matter here: what the output limit is called, and whether they take a JSON
    schema or only plain JSON. A refusal of either is tried once the other way."""
    import openai
    p = PROVIDERS.get(provider, {})
    s = settings()
    # OpenAI's newer models refuse max_tokens; every other server wants it (Ollama ignores the newer name: no limit at all)
    tokens = "max_completion_tokens" if client.base_url.host == "api.openai.com" else "max_tokens"
    extra = (json.loads(s.openai_extra_body) if s.openai_extra_body and (provider == "own" or provider == "openai"
             and str(client.base_url).rstrip("/") == s.openai_base_url.rstrip("/")) else None)
    plain = bool(schema) and (p.get("json") == "object" or (provider, model) in _plain)

    def scrub(s):  # the service's own words, without the key or the SDK's "Error code: 401 - " in front
        s = s.split(" - ", 1)[-1] if s.startswith("Error code: ") else s
        return (s.replace(client.api_key, "…") if client.api_key else s)[:500]
    swapped = False
    while True:
        kw = {"model": model, tokens: max_tokens, "messages": [
            {"role": "system", "content": system + (PLAIN_JSON + json.dumps(schema) if plain else "")},
            {"role": "user", "content": user}]}
        if schema:
            kw["response_format"] = {"type": "json_object"} if plain else {
                "type": "json_schema", "json_schema": {"name": "result", "schema": schema, "strict": True}}
        try:
            r = client.chat.completions.create(**kw, extra_body=extra)
            break
        except (openai.BadRequestError, openai.UnprocessableEntityError) as e:  # a field this service doesn't take
            said = str(e)
            if tokens in said and not swapped:
                tokens, swapped = ("max_tokens" if tokens == "max_completion_tokens" else "max_completion_tokens"), True
            elif schema and not plain:
                plain = True
                _plain.add((provider, model))
            else:
                raise LLMError(f"{provider} {e.status_code}: {scrub(said)}") from e
        except openai.APIStatusError as e:
            raise LLMError(f"{provider} {e.status_code}: {scrub(str(e))}") from e
        except openai.APIConnectionError as e:
            raise LLMError(f"{provider} connection: {e}") from e
    choice = r.choices[0]
    if choice.finish_reason == "length":
        raise LLMError("output truncated (max_tokens)")
    u = r.usage
    if u is None:  # a few self-hosted servers don't count
        return choice.message.content or "", dict(input_tokens=0, cache_read=0, cache_write=0, output_tokens=0)
    # A server of your own may cut a prompt too long for its window and still answer (Ollama does); services refuse one.
    # ponytail: bytes/4 is under every count measured, so this catches a cut of over half: the window setting prevents the rest
    sent = len((system + user).encode()) // 4
    yours = provider == "own" or provider == "openai" and client.base_url.host != "api.openai.com"
    if yours and u.prompt_tokens and u.prompt_tokens < sent // 2:
        raise LLMError(f"{provider} read only {u.prompt_tokens} of about {sent} prompt tokens: its context window is too small. "
                       "Raise it (Ollama: OLLAMA_CONTEXT_LENGTH) and set MAP_REDUCE_THRESHOLD_TOKENS to half of it")
    # Cache reads: OpenAI, Gemini and Qwen in prompt_tokens_details; DeepSeek in prompt_cache_hit_tokens.
    hit = (getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0)
           or getattr(u, "prompt_cache_hit_tokens", 0) or 0)
    return choice.message.content or "", dict(input_tokens=u.prompt_tokens - hit, cache_read=hit,
                                              cache_write=0, output_tokens=u.completion_tokens)


def _call_fake(system, user, schema):
    out = fake_responder(system, user, schema)
    text = out if isinstance(out, str) else json.dumps(out)
    return text, dict(input_tokens=(len(system) + len(user)) // 4, cache_read=0, cache_write=0,
                      output_tokens=len(text) // 4)


def conform(data, schema: dict):
    """Bend a reply into the schema's shape. A service that takes only plain JSON may leave a field out, give a number
    as text or a list as null, and the code that reads the notes must not trip on that."""
    if "anyOf" in schema:  # a string or null
        return None if data is None else conform(data, schema["anyOf"][0])
    t = schema.get("type")
    if t == "object":
        d = data if isinstance(data, dict) else {}
        return {k: conform(d.get(k), s) for k, s in schema["properties"].items()}
    if t == "array":
        return [x for x in (conform(i, schema["items"]) for i in (data if isinstance(data, list) else [])) if x is not None]
    if t == "integer":
        try:
            return int(data)
        except (TypeError, ValueError):
            return None
    if t == "boolean":
        return bool(data)
    return str(data) if isinstance(data, (str, int, float)) else ""


def _read(text: str, schema: dict | None, model_key: str):
    if not schema:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        a, b = text.find("{"), text.rfind("}")  # plain JSON sometimes comes in ``` fences or after a sentence
        try:
            data = json.loads(text[a:b + 1]) if 0 <= a < b else None
        except json.JSONDecodeError:
            data = None
    if not isinstance(data, dict):
        raise LLMError(f"{model_key} did not reply with a JSON object")
    return conform(data, schema)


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
        return LLMResult(text=text, data=_read(text, schema, model_key), model=model_key, local_cache_hit=True)
    if provider not in ("anthropic", "fake", *PROVIDERS):
        raise LLMError(f"unknown provider {provider}")
    api_key, url = _creds(db, provider, org_id) if provider != "fake" else ("", "")

    db.commit()  # gives the connection back: an answer can take a minute, and the pool is shared by everyone
    t0 = time.monotonic()
    flat = (context + "\n\n" if context else "") + user
    if provider == "anthropic":
        text, usage = _call_anthropic(_anthropic(api_key), model, system, user, schema, max_tokens, context, effort,
                                      cache_prompt)
    elif provider == "fake":
        text, usage = _call_fake(system, flat, schema)
    else:
        text, usage = _call_openai(_openai(url, api_key), provider, model, system, flat, schema, max_tokens)
    latency = int((time.monotonic() - t0) * 1000)

    cost = pricing.llm_cost(model_key, usage["input_tokens"], usage["output_tokens"],
                            usage["cache_read"], usage["cache_write"])
    record(db, task, provider, model, org_id=org_id, meeting_id=meeting_id, cost=cost, latency_ms=latency,
           **usage)
    db.commit()  # it is paid for, so a later failure must not undo the bill
    data = _read(text, schema, model_key)
    if use_cache:
        db.merge(LLMCache(key=key, meeting_id=meeting_id, response={"text": text}))
        db.commit()
    log.info("llm task=%s model=%s in=%s cr=%s cw=%s out=%s cost=%.5f ms=%s", task, model_key,
             usage["input_tokens"], usage["cache_read"], usage["cache_write"], usage["output_tokens"], cost, latency)
    return LLMResult(text=text, data=data, model=model_key, latency_ms=latency, cost=cost, **usage)


OK_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}


def check(choice: dict, key: str):
    """One small call per model with settings an admin is about to save, so a wrong key or model shows at once."""
    p = choice["provider"]
    for model in dict.fromkeys(m for m in (choice["model"], choice.get("strong_model")) if m):
        args = (model, "You check that an AI service works.", 'Reply {"ok": true}.', OK_SCHEMA, 2000)
        quick = dict(timeout=30, max_retries=1)  # an admin is waiting
        if p == "anthropic":
            text, _ = _call_anthropic(_anthropic(key).with_options(**quick), *args, None, "low")
        else:
            text, _ = _call_openai(_openai(choice.get("url") or PROVIDERS[p]["url"], key).with_options(**quick), p, *args)
        _read(text, OK_SCHEMA, f"{p}:{model}")


# ---------------------------------------------------------------- Anthropic Message Batches (50% off)

def batch_submit(db, requests: list[dict], org_id=None) -> str:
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
    return _anthropic(_creds(db, "anthropic", org_id)[0]).messages.batches.create(requests=reqs).id


def batch_results(db, batch_id: str, model_key: str, task: str, org_id=None, meeting_id=None) -> dict | None:
    """None while running; else {custom_id: parsed JSON or None on error}. Records usage at batch prices."""
    import anthropic
    try:
        c = _anthropic(_creds(db, "anthropic", org_id)[0])
    except LLMError:
        return {}  # the organisation has chosen another provider since: the caller makes a normal call with it
    try:
        if c.messages.batches.retrieve(batch_id).processing_status != "ended":
            return None
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, anthropic.NotFoundError):
        return {}  # sent with a key the organisation has changed since: the caller makes a normal call instead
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
