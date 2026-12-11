# Hub and Memory

## File-Based Blackboard Hub

```text
<project>/.ai_workspace/
├── board.md                # Shared task table (ID, Role, Assigned CLI, Owned Files, Depends On, Status)
├── status.md               # Current stage, active mode, latest status
├── progress.md             # Append-only ledger of stages, decisions, and commit hashes (recovery map)
├── context_summary.md      # Concise final/stage summary
├── acceptance_criteria.md  # User-approved pass/fail checks
└── adr/
    └── 0001-<slug>.md      # Architecture Decision Records

memory_vault/
└── troubleshooting/
    └── YYYYMMDD-<slug>.md  # Cross-project reusable pitfall notes
```

Status of each piece:
- `status.md`, `context_summary.md`, `acceptance_criteria.md`, and `adr/NNNN-<slug>.md` use the
  same names and layout as the optional Python backend, so the two stay interchangeable.
- `board.md` and `progress.md` are conventions of this skill. The optional backend does not read
  or write them.
- `memory_vault/troubleshooting/` is where reusable notes live. Put the vault where the user
  prefers (a shared folder outside any one project is typical). Ask if unsure. In skill-only mode,
  read matching Markdown files directly by `Title` and `Fix` (SQLite FTS5 indexing applies only
  when the optional Python MCP server in `references/optional-backend.md` is enabled).
- Add both `.ai_workspace/` and `memory_vault/` (if the vault is kept inside the project) to
  `.gitignore` if the user does not want them committed. Do not commit or edit `.gitignore`
  without confirmation.

## Working State vs. Deliverables Separation

Keep ephemeral orchestration state separate from durable project deliverables:

| Folder | Role | Git Tracking | What Belongs Here |
|--------|------|--------------|-------------------|
| `.ai_workspace/` | Working state & coordination hub | Local-only (gitignored) | `board.md`, `status.md`, `progress.md`, `context_summary.md`, `acceptance_criteria.md`, working `adr/` |
| `memory_vault/troubleshooting/` | Cross-task pitfall memory | Shared outside repo, or gitignored | 4-section troubleshooting notes (`Symptom`, `Root Cause`, `Fix`, `Prevention`) |
| `docs/` & source directories | Durable human-facing deliverables | Committed to repo | Production code, tests, user/architecture docs, published ADRs |

Rule: never treat `.ai_workspace/` as the final home for user-facing documentation, and never
clutter `docs/` with transient handoff notes or task-lock tables.

## Idempotent Workspace Initialization (always runs before Stage 1)

Run this checklist before Stage 1—even if Stage 0 Steps 1-4 were skipped because the user already
specified their roster and tier. Every step is **idempotent**: create only what is missing, and
**never overwrite** existing files so re-running or resuming a task is always safe.

1. Ensure hub directories exist:
   - `<project>/.ai_workspace/`
   - `<project>/.ai_workspace/adr/`
2. Ensure skeleton files exist (create only if absent):
   - `.ai_workspace/board.md`: header 2 lines only (column header + divider, no sample rows)
   - `.ai_workspace/status.md`: initial 5-line skeleton (template below)
   - `.ai_workspace/progress.md`: append-only ledger header (template below)
3. Check `.gitignore` (git repos only): if inside a git repo and `.ai_workspace/` is not listed,
   show the user the line to add and ask before editing `.gitignore`. Skip outside a git repo.
4. Do **not** eagerly create `<project>/memory_vault/troubleshooting/` during init. If the user
   has not already specified or skipped a vault path in the Setup Gate, ask where they keep it
   (a shared folder outside the repo is typical; in `auto`/`turbo`, skip asking) and create it
   lazily in Stage 5 only when saving the first troubleshooting note.

Initial `status.md` skeleton (keep under the 300-char read budget):

```markdown
# Status
- Stage: init
- Mode: <multi-cli | single-agent>
- Tier: <request_review | default | auto | turbo>
- Roster: researcher=<cli>, planner=<cli>, builder=<cli>, reviewer=<cli>
- Last update: YYYY-MM-DD HH:MM - workspace initialized
```

## Shared Instruction Spine (`AGENTS.md` + Tool Pointers)

When multiple AI CLIs touch the same repository, separate tool-specific configs drift quickly.
Offer this as an explicit opt-in during the Stage 0 Setup Gate (default: skip) if the project has
no `AGENTS.md` yet:

- **Single source of truth (`AGENTS.md`):** create a concise root `AGENTS.md` describing project
  purpose, build/test commands, non-negotiable guardrails, and where `.ai_workspace/` and `docs/`
  live.
- **Tool-specific pointers (`CLAUDE.md`, `GEMINI.md`):** create thin pointer files only when
  absent so each CLI points to the same root rules in `AGENTS.md`.
- **Safety rule:** **never overwrite** an existing `AGENTS.md`, `CLAUDE.md`, or `GEMINI.md`, and
  never create them on an implicit `go` reply without explicit opt-in.

Minimal `AGENTS.md` skeleton:

```markdown
# Project Instructions (`AGENTS.md`)

- **Goal:** <1-line project summary>
- **Verify command:** `<test / lint command>`
- **Guardrails:** never run `git commit`, `git push`, or `git merge` without explicit user approval.
- **State vs. deliverables:** working hub is `.ai_workspace/` (read `progress.md` and `status.md`
  when resuming); durable documentation lives in `docs/`.
```

Minimal pointer for `CLAUDE.md` (create only if missing; uses Claude Code's `@` file import):

```markdown
@AGENTS.md

Follow `AGENTS.md` in the repository root as the single source of project instructions.
```

Minimal pointer for `GEMINI.md` or other CLI-specific files (create only if missing; verify
whether `@` import is supported in the installed CLI version before relying on automatic
inclusion):

```markdown
Read and follow `AGENTS.md` in the repository root as the single source of project instructions.
```

## Append-Only Progress Ledger (`progress.md`) & Compaction Recovery

Chat windows get compacted or closed mid-task. Treat disk state and git history as the source of
truth—never rely on faded chat memory.

- **Append-only rule:** add one line per stage transition, gate decision, fallback switch, or
  final verdict. Never delete or rewrite prior entries.
- **Compaction / resume rule:** when starting a follow-up session or after context compaction,
  read the latest entries of `.ai_workspace/progress.md`, `.ai_workspace/status.md`, and (when in
  a git repo) `git log --oneline -n 10` before taking any action.

Template (`.ai_workspace/progress.md`):

```markdown
# Progress Ledger (append-only)

| Timestamp | Stage | Event / Decision | Artifacts / Ref |
|-----------|-------|------------------|-----------------|
| 2026-01-15 10:00 | init | Roster confirmed (default tier, agy + claude) | `board.md`, `status.md` |
| 2026-01-15 10:04 | plan_gate | Plan approved (3 acceptance criteria) | `adr/0001-rate-limit.md`, pre-build `a1b2c3d` |
| 2026-01-15 10:09 | review | Loop 1 failed (1 issue) -> returned to build | `src/auth/limiter.py` |
| 2026-01-15 10:12 | finalize | Passed (loop 2); awaiting user commit decision | `src/auth/limiter.py`, `tests/test_limiter.py` |
```

## Single-Writer Rule and Dispatcher Pattern

Only the Conductor writes hub files. Delegated CLIs return text; you decide what lands on disk.

```text
1. write to hub        update board.md / status.md, assemble the handoff
2. wake stage CLI      invoke the CLI (or switch role, in Single-Agent mode) with the handoff
3. record returned delta   read its output, extract the result, write it to the hub
```

Never let two agents write the same file. Never let a builder edit `board.md`, `progress.md`, or
ADRs.

## `board.md` Template (with file-ownership locking)

```markdown
# Board

| ID  | Role       | Assigned CLI | Owned Files                 | Depends On | Status      |
|-----|------------|--------------|-----------------------------|------------|-------------|
| T01 | researcher | agy          | (read-only)                 | -          | done        |
| T02 | planner    | claude       | (read-only)                 | T01        | done        |
| T03 | builder    | claude       | src/auth/**, tests/auth/**  | T02        | in_progress |
| T04 | reviewer   | agy          | (read-only)                 | T03        | blocked     |
```

Status values: `todo`, `in_progress`, `blocked`, `done`, `failed`.

Locking rules:
- **Owned Files** is the write lock. Before assigning a builder task, check that no other
  `in_progress` row owns an overlapping path. If one does, set the new task to `blocked` and
  make it depend on the other.
- Read-only roles own no files.
- A builder may edit only paths in its row. If it needs another file, stop, update the row,
  and re-check overlaps first.
- Release the lock by setting the row to `done` or `failed`.
- With 3 or more roles, update the table before every dispatch, not after.

## 4-Part Handoff Compaction Template

Use this instead of forwarding a stage's full output or transcript. Same four parts as the
reference backend's `build_handoff`.

```markdown
## 1. Immutable Core Goal (the "Why")
<the user's original request and the reason behind it, unchanged>

## 2. Locked Decisions & Acceptance Criteria
- <decision taken in the approved plan>
Acceptance criteria:
- <verifiable pass/fail check>

## 3. Previous-Stage Result (<stage name>)
<concise result, at most ~1,500 characters; cut the rest and say how much was cut>
Changed files: <list, or "none">

## 4. Next-Stage Instruction
<one concrete task for the next role, including its access limit and "do not commit or push">
```

Rules: part 1 never changes between stages; part 3 is a summary, not a transcript; part 4 is
written for exactly one role.

## Token and Memory Budget Caps

Six of the seven caps match the reference backend (v0.1.0): the 1,500-character handoff cap in
`context_compactor.py`, and the 300 / 800 / 500 / 8 existing-memory caps plus the top-5
troubleshooting search in `nodes.py`. The `progress.md` read cap (latest <= 15 entries) is a
skill-only convention; the optional backend does not read `progress.md`. Apply these budgets when
you orchestrate by hand.

| Item                                  | Budget                          |
|---------------------------------------|---------------------------------|
| Previous-stage result in a handoff    | <= 1,500 characters             |
| `status.md` read into a prompt        | <= 300 characters               |
| `progress.md` read on resume          | latest <= 15 entries (~600 chars) |
| `context_summary.md` read into a prompt | <= 800 characters             |
| `acceptance_criteria.md` read into a prompt | <= 500 characters         |
| ADRs surfaced to a stage              | latest <= 8 titles (titles only) |
| Troubleshooting notes surfaced        | top ~5 matches, Fix line only    |

Keep mutable summary files (`status.md`, `context_summary.md`, `acceptance_criteria.md`) short on
disk too: summarize them rather than truncating mid-sentence, and never paste a whole file into a
handoff. **Exception: `progress.md` is strictly append-only**—keep all historical rows on disk and
slice only the latest ~15 entries when reading it into a prompt.
