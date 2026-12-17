"""One Sarvam chat call, to check the key works. Run: .venv\\Scripts\\python.exe scripts\\sarvam_hello.py
The key is read from SARVAM_API_KEY in .env (or the environment) and never printed."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sarvamai import SarvamAI

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
client = SarvamAI(api_subscription_key=os.environ["SARVAM_API_KEY"])
reply = client.chat.completions(
    model="sarvam-105b-conversations",
    messages=[{"role": "user", "content": "Say hello in one short sentence, in Telugu and in English."}],
    max_tokens=200,
)
print(reply.choices[0].message.content)
