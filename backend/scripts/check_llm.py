"""Live check of the LLM connection configured in .env (makes 3 small paid requests).

Usage:  python scripts/check_llm.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.llm import LLMClient, LLMError  # noqa: E402


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        with LLMClient() as llm:
            print(f"Model configured: {llm.settings.llm_model}")

            r = llm.chat([{"role": "user", "content": "Reply with exactly: OK"}],
                         max_tokens=50, purpose="check")
            print(f"[1] plain        -> {r.content.strip()!r:12} served by {r.model}, "
                  f"{r.prompt_tokens + r.completion_tokens} tokens, ${r.cost_usd:.6f}, {r.latency_s}s")

            r = llm.chat([{"role": "user", "content": "أجب بكلمة واحدة: ما عاصمة مصر؟"}],
                         reasoning=True, max_tokens=800, purpose="check")
            print(f"[2] reasoning+AR -> {r.content.strip()!r:12} reasoning tokens={r.reasoning_tokens}, "
                  f"${r.cost_usd:.6f}, {r.latency_s}s")

            data = llm.chat_json([
                {"role": "system", "content": "You return JSON only."},
                {"role": "user", "content": 'Classify the domain of a table with columns '
                 '[invoice_id, date, product, quantity, unit_price]. '
                 'Return {"domain": "...", "confidence": 0-1}.'},
            ], max_tokens=200, purpose="check")
            print(f"[3] json mode    -> {data}")
    except LLMError as exc:
        print(f"FAILED: {exc}")
        return 1
    print("LLM connection OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
