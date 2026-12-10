# Hub and Memory

## File-Based Blackboard Hub

```text
<project>/.ai_workspace/
├── board.md                # Shared task table (ID, Role, Assigned CLI, Owned Files, Depends On, Status)
├── status.md               # Current stage, active mode, latest status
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
- `board.md` is a convention of this skill. The optional backend does not read or write it.
- `memory_vault/troubleshooting/` is where reusable notes live. Put the vault where the user
  prefers (a shared folder outside any one project is typical). Ask if unsure. Notes are
  matched by `Title` and surfaced by `Fix`, as in the reference backend.
- Add both `.ai_workspace/` and `memory_vault/` (if the vault is kept inside the project) to
  `.gitignore` if the user does not want them committed. Do not commit them yourself.

## Single-Writer Rule and Dispatcher Pattern

Only the Conductor writes hub files. Delegated CLIs return text; you decide what lands on disk.

```text
1. write to hub        update board.md / status.md, assemble the handoff
2. wake stage CLI      invoke the CLI (or switch role, in Single-Agent mode) with the handoff
3. record returned delta   read its output, extract the result, write it to the hub
```

Never let two agents write the same file. Never let a builder edit `board.md` or ADRs.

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

All six caps match the reference backend (v0.1.0): the 1,500-character handoff cap in
`context_compactor.py`, and the 300 / 800 / 500 / 8 existing-memory caps plus the top-5
troubleshooting search in `nodes.py`. Apply the same budgets when you orchestrate by hand.

| Item                                  | Budget                          |
|---------------------------------------|---------------------------------|
| Previous-stage result in a handoff    | <= 1,500 characters             |
| `status.md` read into a prompt        | <= 300 characters               |
| `context_summary.md` read into a prompt | <= 800 characters             |
| `acceptance_criteria.md` read into a prompt | <= 500 characters         |
| ADRs surfaced to a stage              | latest <= 8 titles (titles only) |
| Troubleshooting notes surfaced        | top ~5 matches, Fix line only    |

Keep the files short on disk too. If a file outgrows its budget, summarize it rather than
truncating mid-sentence, and never paste a whole file into a handoff.
