"""Server-side Sarvam chat integration."""
import os
from pathlib import Path

from dotenv import load_dotenv
from sarvamai import SarvamAI

load_dotenv(Path(__file__).resolve().parents[3] / ".env", override=False)

MODEL = "sarvam-105b-conversations"


def client():
    key = os.environ.get("SARVAM_API_KEY")
    if not key:
        raise RuntimeError("Sarvam is not configured.")
    return SarvamAI(api_subscription_key=key, timeout=30)


def complete(messages: list[dict[str, str]], max_tokens: int = 600) -> str:
    response = client().chat.completions_v2(
        model=MODEL, messages=messages, max_tokens=max_tokens, temperature=0.2,
        request_options={"max_retries": 0},
    )
    return response.choices[0].message.content or ""
