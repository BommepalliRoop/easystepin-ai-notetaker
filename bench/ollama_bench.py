"""Speed and memory of a model served by Ollama, sent the app's own notes request. Run from the repo root.

    python bench/ollama_bench.py sweep CASE.ref.json [--ctx 4096 8192 16384 32768]
    python bench/ollama_bench.py concurrent CASES_DIR [--n 1 2 4 8]

sweep: for each context window, a notes request filling about half of it or more is sent through Ollama's own API
(the window is a per-request option there). It reports load time, reading and writing speed, and GPU memory.
concurrent: n meetings' notes requested at once through /v1, exactly as the app calls it (OPENAI_BASE_URL,
OPENAI_EXTRA_BODY and the model from LLM_EXTRACT). Ollama runs at most OLLAMA_NUM_PARALLEL of them together.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import notes  # noqa: E402

BASE = os.environ.get("OPENAI_BASE_URL", "http://127.0.0.1:11434/v1")
MODEL = os.environ.get("LLM_EXTRACT", "openai:qwen3:32b-q4_K_M").split(":", 1)[1]


def prompt(ref: dict, budget: int | None = None) -> str:
    """The app's notes prompt for a case, cut to `budget` planned tokens."""
    rows = [(i, s["speaker"], s["start"], s["text"]) for i, s in enumerate(ref["segments"])]
    head = notes.header(ref["title"], datetime.fromisoformat(ref["date"]), ref["participants"],
                        ref.get("notes_language", "auto"))
    body = notes.compact(rows, {})
    while budget and notes.est_tokens(body) > budget:
        body = body[:int(len(body) * 0.95)].rsplit("\n", 1)[0]
    return head + body


def gpu() -> list[int]:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def sweep(case: Path, sizes: list[int]):
    ref, root = json.loads(case.read_text()), BASE.removesuffix("/v1")
    for ctx in sizes:
        user = prompt(ref, int(ctx * 0.4) - 1000)  # Qwen counts English lines at up to 1.6x the plan: room left
        t0 = time.monotonic()
        r = httpx.post(f"{root}/api/chat", timeout=3600, json={
            "model": MODEL, "stream": False, "think": False, "format": notes.SCHEMA,
            "options": {"num_ctx": ctx, "num_predict": 256, "temperature": 0},
            "messages": [{"role": "system", "content": notes.SYSTEM}, {"role": "user", "content": user}]}).json()
        wall = time.monotonic() - t0
        ps = next((m for m in httpx.get(f"{root}/api/ps").json().get("models", []) if m["name"] == MODEL), {})
        print(json.dumps({
            "ctx": ctx, "planned_tokens": notes.est_tokens(notes.SYSTEM + user), "prompt_tokens": r.get("prompt_eval_count"),
            "load_s": round(r.get("load_duration", 0) / 1e9, 1),
            "read_tok_s": round(r["prompt_eval_count"] / (r["prompt_eval_duration"] / 1e9), 1),
            "write_tok_s": round(r["eval_count"] / (r["eval_duration"] / 1e9), 2), "output_tokens": r["eval_count"],
            "wall_s": round(wall, 1), "gpu_mib": gpu(), "on_gpu": round(ps.get("size_vram", 0) / max(1, ps.get("size", 1)), 3),
            "model_mib": round(ps.get("size", 0) / 2**20), "ps_context": ps.get("context_length")}), flush=True)


def concurrent(cases: Path, ns: list[int]):
    import openai
    from app.ai import _call_openai
    refs = [json.loads(p.read_text()) for p in sorted(cases.glob("*.ref.json"))]
    users = [prompt(r) for r in refs]
    client = openai.OpenAI(base_url=BASE, api_key=os.environ.get("OPENAI_API_KEY", "ollama"), timeout=3600, max_retries=0)

    def one(k: int):
        t0 = time.monotonic()
        _, u = _call_openai(client, "openai", MODEL, notes.SYSTEM, users[k % len(users)], notes.SCHEMA, 8000)
        return time.monotonic() - t0, u

    for n in ns:
        t0 = time.monotonic()
        with ThreadPoolExecutor(n) as pool:
            done = list(pool.map(one, range(n)))
        wall = time.monotonic() - t0
        out = sum(u["output_tokens"] for _, u in done)
        print(json.dumps({"n": n, "wall_s": round(wall, 1), "latency_s": sorted(round(t, 1) for t, _ in done),
                          "output_tokens": out, "total_write_tok_s": round(out / wall, 2),
                          "prompt_tokens": [u["input_tokens"] + u["cache_read"] for _, u in done],
                          "gpu_mib": gpu()}), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["sweep", "concurrent"])
    ap.add_argument("path", type=Path)
    ap.add_argument("--ctx", type=int, nargs="+", default=[4096, 8192, 16384, 32768])
    ap.add_argument("--n", type=int, nargs="+", default=[1, 2, 4, 8])
    a = ap.parse_args()
    sweep(a.path, a.ctx) if a.what == "sweep" else concurrent(a.path, a.n)
