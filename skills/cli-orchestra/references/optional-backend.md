# Optional Backend

**You do not need any of this.** `SKILL.md` and its references run entirely on your agent's
file and shell tools. This page is for users who later want the same workflow executed by
deterministic code instead of by an agent following instructions.

## How to enable (manual user setup)

Do **not** clone repositories or run package installation commands automatically from this skill.
If the user wants the optional Python backend, direct them to inspect and follow the manual
installation steps in the project's top-level `README.md`.

Once installed manually by the user, the local server starts with `python -m backend.app`
(prints a local `127.0.0.1` URL with a one-time token) and includes a built-in `"demo"` preset
(`fake: true`) that runs `FakeRunner` without calling any real CLI.

## What the Python backend adds

- **LangGraph pipeline** with SQLite checkpointing, so a paused run (a gate waiting for the
  user) can resume after a restart.
- **FastAPI local server with SSE streaming** for run events, gates, and follow-up runs.
- **`FakeRunner` demo mode** that exercises the whole pipeline without calling any real CLI,
  useful for trying the workflow at no subscription cost.
- **Standalone stdio MCP memory server** with an SQLite FTS5 index over the troubleshooting
  notes, plus read/write tools for the `.ai_workspace/` files.
- The same four autonomy tiers, handoff compaction, review loop limit, and CLI fallback
  described in `SKILL.md`, implemented in code.

## Requirements

- Python 3.12 or newer.
- For real (non-demo) runs: the `claude` and/or `agy` CLIs installed and logged in.
- Licensed MIT, like this skill.

## How it relates to the skill

- The hub file names (`status.md`, `context_summary.md`, `acceptance_criteria.md`,
  `adr/`) and the troubleshooting note format are shared, so notes written by the skill can be
  indexed by the backend later. See `references/output-schemas.md`.
- `board.md` is specific to the skill; the backend does not use it.
- The backend's built-in CLI fallback knows the `claude` and `agy` pair. The skill's adapter
  contract is more general, but only those two adapters are verified.
- Neither the skill nor the backend syncs MCP servers live across CLIs or transfers a session
  from one CLI to another.

See the repository README for installation and current feature status.
