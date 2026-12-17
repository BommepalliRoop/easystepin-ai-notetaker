# Run 17: installs, downloads the model, asks, saves every reply as it comes, then stops the AI server.
import hashlib, json, os, subprocess, sys, time
W, t0 = "/kaggle/working/", time.time()
def say(*a): print(f"[{time.time() - t0:.0f} s]", *a, flush=True)
def sh(name, script, **kw):
    with open(W + name + ".log", "a") as f:
        return subprocess.run(["bash", "-c", script], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw).returncode
say("packages", sh("pip", "pip install -q 'fastapi>=0.115' 'sqlalchemy>=2.0' 'alembic>=1.13' 'psycopg[binary]>=3.2' 'pgvector>=0.3' 'pydantic-settings>=2.4' 'authlib>=1.3' 'itsdangerous>=2.2' 'httpx>=0.27' 'anthropic>=0.60' 'openai>=1.50' 'cryptography>=43' 'python-docx>=1.1'"))
app = "/tmp/app"
say("code", sh("git", f"rm -rf {app}; git clone -q https://github.com/BommepalliRoop/easystepin-ai-notetaker.git {app} && cd {app} && git checkout -q d07dd42c685379325cce7cb3895e4291cd6c9285 && git apply {W}cases.diff && cp {W}decisions_bench.py bench/"))
env = {**os.environ, "ENV_FILE": "/dev/null", "ENV": "development", "OPENAI_BASE_URL": "http://127.0.0.1:11434/v1", "OPENAI_EXTRA_BODY": '{"reasoning_effort": "none"}',
       "LLM_EXTRACT": "openai:qwen3:32b-q4_K_M", "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": "/tmp/ollama_models", "OLLAMA_CONTEXT_LENGTH": "16384",
       "OLLAMA_NUM_PARALLEL": "1", "CUDA_VISIBLE_DEVICES": "0,1"}
same = subprocess.run([sys.executable, "-c", "import sys, json, hashlib; sys.path.insert(0, 'bench'); import decisions_bench as B; c = B.build(); h = lambda s: hashlib.sha256(s.encode()).hexdigest(); print(h(json.dumps([[n, x.user] for n, x in c.items()]))[:16], h(B.system('old'))[:12], h(B.system('new'))[:12])"],
                      cwd=app, env=env, capture_output=True, text=True)
say("requests", same.stdout.strip(), same.stderr[-300:])
assert same.stdout.split() == "f471a237dd438f26 ebcba22df4da 7ad759f3a8cd".split(), "not the same requests as on the Mac"
assert sh("gpu", "nvidia-smi") == 0, "no GPU here: stopped before the model download"
say("ollama", sh("install", "export DEBIAN_FRONTEND=noninteractive; which zstd || (apt-get update -qq && apt-get install -y -qq zstd); which ollama || (curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION=0.40.22 sh); ollama --version"))
server = subprocess.Popen(["ollama", "serve"], env=env, stdout=open(W + "ollama.log", "w"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
try:
    time.sleep(5)
    say("model", sh("pull", "ollama pull qwen3:32b-q4_K_M", env=env))
    def ask(*a): say("asked", a, subprocess.run([sys.executable, "-u", "bench/decisions_bench.py", "ask", W + "run17.jsonl", *a], cwd=app, env=env, stdin=subprocess.DEVNULL).returncode)
    for a in json.loads(open(W + "plan.json").read()): ask(*a)
finally:
    server.terminate()
    say("ALL DONE")
