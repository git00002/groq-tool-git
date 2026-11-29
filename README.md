# Groq Local Tool — git sync plugin

A plugin tool for Christopher's Groq local-tools build
(`groq_local_tools.py`): the agent itself can check git status,
pull, commit (with its reasoning summary in the commit body),
and push — the agentic layer on top of the boring-reliable cron
sync in `~/workspace/groq-sync/git_sync.py`.

## Tools

- `git_status` — branch, changed files, current `__version__`,
  how many messages are in `history.jsonl`.
- `git_pull` — `git pull --rebase`, so the agent gets the newest
  code and conversation history at startup.
- `git_commit(reasoning)` — commits code + history. Bumps
  `__version__` (patch) only if code changed; history-only
  commits don't bump it. Reasoning goes in the commit body.
  Never stages `*.toml`, `.env`, or token files.
- `git_push` — pushes with `GITHUB_TOKEN` from the environment.
  No token set → safe refusal, committed locally.

## Install

```sh
mkdir -p ~/.groq_tools/plugins
cp -r ~/workspace/groq-tool-git ~/.groq_tools/plugins/
# set GROQ_GIT_REPO to your project repo, e.g. in the agent's env:
export GROQ_GIT_REPO=~/workspace
```

Start the agent, check `/plugins`, then try with no model involved:

    /call git_status
    /call git_commit {"reasoning": "summarised the nmap plugin work"}

## Test (offline, no key, no network)

    python3 test_tool.py

Verified 2026-11-28: passes against temp local git repos.
Push is tested only as "no token → refused safely".
