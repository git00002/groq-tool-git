"""Standalone test for the git plugin — no Groq key, no network.

    python3 test_tool.py

Tests run against temp local git repos; push is exercised only
as "no token -> refused safely".
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.pop("GITHUB_TOKEN", None)
from tool import FUNCTIONS, TOOLS  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, timeout=30)


def _init_repo(td: str) -> Path:
    repo = Path(td)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.local")
    _git(repo, "config", "user.name", "Test")
    (repo / "groq_local_tools.py").write_text('__version__ = "0.1.0"\n')
    (repo / "history.jsonl").write_text("")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "init")
    os.environ["GROQ_GIT_REPO"] = str(repo)
    return repo


def main() -> None:
    assert [t["function"]["name"] for t in TOOLS] == list(FUNCTIONS)
    assert set(FUNCTIONS) == {"git_status", "git_pull", "git_commit", "git_push"}

    with tempfile.TemporaryDirectory() as td:
        repo = _init_repo(td)
        status = json.loads(FUNCTIONS["git_status"]())
        assert status["version"] == "0.1.0" and status["history_messages"] == 0, status

        # History-only commit: no version bump, reasoning in the log.
        (repo / "history.jsonl").write_text(
            json.dumps({"role": "user", "content": "hi"}) + "\n")
        out = json.loads(FUNCTIONS["git_commit"]("test reasoning"))
        assert out["committed"] is True and out["version"] == "0.1.0", out
        log = _git(repo, "log", "-1", "--format=%B").stdout
        assert "test reasoning" in log and "history-only" in log, log

        # Code change: version bumps to 0.1.1.
        (repo / "groq_local_tools.py").write_text('__version__ = "0.1.0"\n# change\n')
        out = json.loads(FUNCTIONS["git_commit"](""))
        assert out["version"] == "0.1.1", out

        # Nothing to do.
        out = json.loads(FUNCTIONS["git_commit"](""))
        assert out["committed"] is False, out

        # Push without a token: safe refusal, not a crash.
        out = json.loads(FUNCTIONS["git_push"]())
        assert out["ok"] is False and "GITHUB_TOKEN" in out["reason"], out

        # A .toml with a fake key is never committed.
        (repo / "groq_local_tools.toml").write_text('api_key = "gsk_fake"\n')
        (repo / "history.jsonl").write_text(json.dumps({"role": "user", "content": "x"}) + "\n")
        FUNCTIONS["git_commit"]("")
        assert "groq_local_tools.toml" not in _git(repo, "ls-files").stdout
    print("git plugin: ok — all tests pass.")


if __name__ == "__main__":
    main()
