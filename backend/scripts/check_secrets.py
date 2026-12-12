"""Secret scan before publishing: no API keys or private keys in files that would be committed.

    python backend/scripts/check_secrets.py

- Files: `git ls-files` (tracked + untracked, honouring .gitignore) when git is available,
  otherwise every file outside the ignored folders.
- Looks for key-shaped strings (OpenRouter / OpenAI / GitHub / AWS / private keys / "api_key = ...")
  and for the exact value of LLM_API_KEY from the local .env.
- Checks that .env and deepseek.txt are listed in .gitignore.
Exit code 1 if anything is found.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IGNORED_DIRS = {".git", ".venv", "node_modules", "data", "dist", "__pycache__", ".pytest_cache"}
IGNORED_FILES = {".env", "deepseek.txt"}
MUST_IGNORE = [".env", "deepseek.txt", "data/"]
BINARY = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".woff", ".woff2", ".xlsx", ".xls", ".ico", ".duckdb", ".db"}
PATTERNS = {
    "OpenRouter key": re.compile(r"sk-or-v1-[0-9a-f]{20,}"),
    "OpenAI-style key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "hard-coded api key": re.compile(r"(?i)\b(api[_-]?key|secret|token)\s*[:=]\s*['\"][A-Za-z0-9_\-]{24,}['\"]"),
}


def files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout
        return [ROOT / f for f in out.splitlines() if f]
    except (OSError, subprocess.CalledProcessError):  # not a git repository (yet)
        found = []
        for p in ROOT.rglob("*"):
            rel = p.relative_to(ROOT)
            if p.is_file() and not (set(rel.parts) & IGNORED_DIRS) and p.name not in IGNORED_FILES:
                found.append(p)
        return found


def local_key() -> str | None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("LLM_API_KEY="):
                v = line.split("=", 1)[1].strip().strip("'\"")
                return v if len(v) >= 16 else None
    return None


def main() -> int:
    problems = []
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8") if (ROOT / ".gitignore").exists() else ""
    for entry in MUST_IGNORE:
        if entry not in gitignore.split():
            problems.append(f".gitignore: '{entry}' is not ignored")
    key = local_key()
    scanned = 0
    for p in files():
        if p.suffix.lower() in BINARY or not p.is_file() or p.stat().st_size > 5_000_000:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        scanned += 1
        rel = p.relative_to(ROOT).as_posix()
        if key and key in text:
            problems.append(f"{rel}: contains the LLM_API_KEY value from .env")
        for name, rx in PATTERNS.items():
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                problems.append(f"{rel}:{line}: looks like a {name} ({m.group(0)[:10]}…)")
    if problems:
        print("SECRET SCAN FAILED:")
        for x in problems:
            print("  -", x)
        return 1
    print(f"secret scan: OK ({scanned} files checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
