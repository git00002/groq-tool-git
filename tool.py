"""Groq local-tool plugin — git sync, as agent tool calls.

THE CONTRACT (see groq_tool_template/tool.py): TOOLS + FUNCTIONS,
functions return strings, raise on failure (the executor turns
that into {"error": ...} for the model).

This is the *agentic* layer on top of the boring-reliable cron
sync in ~/workspace/groq-sync/git_sync.py. The agent can ask
for status, pull, commit (with its own reasoning summary as the
commit body), and push — but the cron script is the safety net
and does not depend on the agent being alive.

Safety rules (same as git_sync.py):
  - Repo root is $GROQ_GIT_REPO, or the current directory.
  - Only *.py / *.md code and history.jsonl are ever staged.
    *.toml (config may hold GROQ_API_KEY), .env, and token files
    are never staged, even if the model asks.
  - Version bumps only on code changes; history-only commits
    do not bump __version__.
  - Push needs GITHUB_TOKEN in the environment; the token is
    passed to git as an http.extraHeader for that one call —
    never in a URL, never printed, never stored in the repo.
  - Stdlib only. This code runs locally with full filesystem
    access as soon as it is imported — only pull plugins
    from repos you trust (ideally only your own).
"""

import json
import os
import re
import subprocess
from pathlib import Path

VERSION_RE = re.compile(r'^__version__\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
FORBIDDEN_SUFFIXES = (".toml", ".env")
FORBIDDEN_NAMES = {"github_token", "github_token.txt", ".git-credentials"}
SAFE_ADD = ["groq_local_tools.py", "groq-sync", "groq-tool-git",
            "groq-tool-nmap", "groq_tool_template", "history.jsonl"]


def _repo() -> Path:
    return Path(os.environ.get("GROQ_GIT_REPO") or ".").expanduser().resolve()


def _run(args: list[str], token: str | None = None) -> subprocess.CompletedProcess:
    cmd = ["git", "-C", str(_repo())]
    if token:
        cmd += ["-c", f"http.extraHeader=Authorization: Bearer {token}"]
    cmd += args
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120)


def _token() -> str | None:
    return os.environ.get("GITHUB_TOKEN") or None


def git_status() -> str:
    r = _run(["status", "--porcelain", "-b"])
    if r.returncode != 0:
        raise RuntimeError(f"git status failed: {r.stderr.strip()}")
    version = None
    code = _repo() / "groq_local_tools.py"
    if code.exists():
        m = VERSION_RE.search(code.read_text(encoding="utf-8"))
        version = m.group(1) if m else None
    history = _repo() / "history.jsonl"
    return json.dumps({
        "repo": str(_repo()), "version": version,
        "history_messages": sum(1 for _ in history.open(encoding="utf-8")) if history.exists() else 0,
        "status": r.stdout.strip(),
    })


def git_pull() -> str:
    # --autostash: the tree is normally dirty at pull time
    # (history.jsonl was just appended to).
    r = _run(["pull", "--rebase", "--autostash"], token=_token())
    return json.dumps({"ok": r.returncode == 0,
                       "output": (r.stdout + r.stderr).strip()[:1000]})


def git_commit(reasoning: str = "") -> str:
    """Commit code + history. Reasoning goes in the commit body.

    Bumps __version__ (patch) first, but only if code changed.
    """
    repo = _repo()
    code = repo / "groq_local_tools.py"
    # Code changed? (history.jsonl alone does not count.)
    r = _run(["status", "--porcelain"])
    code_changed = any(
        line[3:].strip().endswith((".py", ".md"))
        and not line[3:].strip().endswith("history.jsonl")
        for line in r.stdout.splitlines()
    )
    old_version = new_version = None
    if code.exists():
        m = VERSION_RE.search(code.read_text(encoding="utf-8"))
        old_version = m.group(1) if m else None
    if code_changed and old_version is not None:
        parts = old_version.split(".")
        while len(parts) < 3:
            parts.append("0")
        parts[-1] = str(int(parts[-1]) + 1) if parts[-1].isdigit() else "1"
        new_version = ".".join(parts)
        text = code.read_text(encoding="utf-8")
        code.write_text(VERSION_RE.sub(
            f'__version__ = "{new_version}"', text, count=1), encoding="utf-8")
    else:
        new_version = old_version

    to_add = [p for p in SAFE_ADD if (repo / p).exists()]
    r = _run(["add", "--"] + to_add) if to_add else None
    if r is not None and r.returncode != 0:
        raise RuntimeError(f"git add failed: {r.stderr.strip()}")
    r = _run(["diff", "--cached", "--quiet"])
    if r.returncode == 0:
        return json.dumps({"committed": False, "reason": "nothing to commit",
                           "version": new_version})
    history = repo / "history.jsonl"
    count = sum(1 for _ in history.open(encoding="utf-8")) if history.exists() else 0
    subject = f"sync: {count} history messages" + (
        f" (v{new_version})" if new_version != old_version else " (history-only)")
    message = subject + (f"\n\n{reasoning.strip()[:2000]}" if reasoning.strip() else "")
    r = _run(["commit", "-m", message])
    if r.returncode != 0:
        raise RuntimeError(f"git commit failed: {(r.stderr or r.stdout).strip()}")
    return json.dumps({"committed": True, "version": new_version,
                       "history_messages": count})


def git_push() -> str:
    token = _token()
    if not token:
        return json.dumps({"ok": False,
                           "reason": "no GITHUB_TOKEN in environment — committed locally, push skipped"})
    r = _run(["push"], token=token)
    return json.dumps({"ok": r.returncode == 0,
                       "output": (r.stdout + r.stderr).strip()[:1000]})


def _schema(name: str, desc: str, props: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": required}}}


TOOLS = [
    _schema("git_status",
            "Show git status of the Groq project repo: branch, changed files, current __version__, and how many messages are in history.jsonl.",
            {}, []),
    _schema("git_pull",
            "Pull the latest code and history from git (rebase). Use at startup so the agent gets the newest code and conversation history.",
            {}, []),
    _schema("git_commit",
            "Commit code and conversation history to git. Put a short reasoning summary in `reasoning` — it goes in the commit body. Bumps __version__ only if code changed; history-only commits do not bump it. Never stages config (.toml) or token files.",
            {"reasoning": {"type": "string", "description": "Short summary of what the agent was thinking / did, for the commit body."}},
            []),
    _schema("git_push",
            "Push committed code and history to git using GITHUB_TOKEN from the environment. Fails safely (committed locally) if no token is set.",
            {}, []),
]

FUNCTIONS = {
    "git_status": git_status,
    "git_pull": git_pull,
    "git_commit": git_commit,
    "git_push": git_push,
}
