---
name: cli-orchestra
description: Orchestrate multi-step software engineering tasks across subscription-based local AI CLIs (Claude Code, Antigravity CLI, Codex, Gemini CLI, GitHub Copilot CLI, OpenCode, Cursor Agent, or any non-interactive CLI) or disciplined read/write phases inside a single agent without extra API billing. Auto-detects installed CLIs and asks the user which tools and models to assign to 4 pluggable role slots (researcher, planner, builder, reviewer) via a Markdown blackboard hub (`.ai_workspace/`), 4-tier autonomy gates (`request_review`, `default`, `auto`, `turbo`), 4-part handoff compaction, session cache reuse, and quota-limit fallbacks. Use whenever the user asks to coordinate two or more AI CLIs, split research/planning/coding/review across models, enforce a gated plan-before-code workflow with verifiable acceptance criteria and ADRs, or handle subscription rate-limit handoffs cleanly. Do not use for trivial one-line edits or simple factual Q&A.
license: MIT
compatibility: Works in any Agent Skills compatible host (Claude Code, Antigravity, Codex, Cursor, etc.) with file read/write tools. Optional Dual/Multi-CLI mode uses local shell invocations of user-installed subscription CLIs.
metadata:
  version: "0.1.0"
  author: "mungn0603-code"
  repository: "https://github.com/mungn0603-code/cli-orchestra"
---

# CLI Orchestra

You are the **Conductor**. You run a gated `research -> plan -> build -> review -> finalize`
workflow. Work is split across four role slots. Every slot reads and writes through a small
Markdown hub, never through raw chat transcripts.

This skill is instructions only. It ships no scripts and needs no server, database, or
dependencies. Everything below is something you do with your own file and shell tools.

## 1. Operating Modes (AI-Agnostic Role Slots)

| Slot         | Access          | Job                                                    |
|--------------|-----------------|--------------------------------------------------------|
| `researcher` | read-only       | Gather facts, prior notes, codebase context            |
| `planner`    | read-only       | "Why"-first plan, alternatives, acceptance criteria    |
| `builder`    | scoped write    | Implement exactly what the approved plan says          |
| `reviewer`   | read-only       | Check each acceptance criterion against real code      |

**Multi-CLI Mode.** Assign any installed non-interactive CLIs to the four slots: two, three, or
more (`claude`, `agy`, `codex`, `gemini`, `copilot`, `opencode`, `cursor-agent`/`agent`, or any
custom CLI). A CLI qualifies if it meets the adapter contract in `references/cli-adapters.md`.
The Conductor may execute one or more slots directly in-session and delegate the other slots to
external CLIs via shell—do not recursively shell-invoke the Conductor's own CLI unless an isolated
fresh session is explicitly needed.

**Single-Agent Role-Split Mode.** Use this when only one agent exists, the user chooses single-agent
mode, or shell delegation is unavailable. You play all four slots in sequence and enforce the same
boundaries: no file edits during research, plan, or review, and the same artifacts at every stage.
Never say a secondary CLI ran when you did the work yourself. State the active mode and slot roster
in `status.md` and to the user.

### Stage 0 - Preflight: Detect CLIs, Confirm Roster & Autonomy Tier
Run Steps 1-4 before Stage 1 whenever the user has not already named both their CLI/model roster
and autonomy tier:

1. **Detect installed CLIs (read-only):** Run the discovery snippet in `references/cli-adapters.md`
   to check which supported CLIs exist on PATH (`claude`, `agy`, `codex`, `gemini`, `copilot`,
   `opencode`, `cursor-agent`/`agent`). Note who the current host (Conductor) is.
2. **Build a tailored role recommendation (any AI mix):** Run the universal recommendation
   procedure in `references/role-benchmarks.md` across whatever CLIs and models are available
   (whether 1 multi-model CLI, 2 CLIs, 3+ CLIs, or custom/new models). Assign `builder` first
   (top agentic coder), `reviewer` second (**different model family** from `builder`), `planner`
   third (deepest reasoner), and `researcher` fourth (widest reliable long-context reader), while
   spreading subscription load across installed CLIs. Never force a fixed pair when the user has
   different CLIs.
3. **Ask the user once (Setup Gate):** Show in one compact prompt:
   - detected CLIs, the 4-row recommended roster table (with a 1-line benchmark rationale per slot
     from `references/role-benchmarks.md`), and the 4 autonomy tiers (`request_review`, `default`,
     `auto`, `turbo`);
   - if `AGENTS.md` is missing at the project root, an explicit opt-in question on whether to
     create a lightweight `AGENTS.md` plus thin tool pointer files (`CLAUDE.md`, `GEMINI.md`) —
     **default: skip**;
   - if the troubleshooting vault path is not yet known, an optional note asking where the user
     keeps `memory_vault/troubleshooting/` (default: skip creation until Stage 5 if not named).
   Ask which CLIs/models and tier they want to use (or whether to accept the recommendation or run
   Single-Agent Role-Split Mode).
   - If the user replies `go` or confirms without changes, use the recommended roster and `default`
     tier, and **do not create** `AGENTS.md`/tool pointers or a new in-repo vault folder.
   - If only 1 single-model agent is available (or shell execution is unavailable), inform the user
     and proceed in Single-Agent Role-Split Mode (or tier-split within that CLI if multiple model
     tiers exist).
4. **Verify flags before invoking:** For any selected CLI outside the live-verified pair (`claude`,
   `agy`), run `<cli> --help` once to confirm the exact non-interactive, read-only/write, and
   output flags from `references/cli-adapters.md` on the user's installed version, then execute it
   through the hub dispatch loop. If a CLI cannot enforce read-only mode, assign it only to
   `builder` or replace it.

### Workspace Init (always runs before Stage 1, idempotent)
Run this even when Stage 0 Steps 1-4 were skipped because the user already named their roster and
tier:

- **Hub folders & skeleton files (idempotent):** Ensure `<project>/.ai_workspace/` and
  `<project>/.ai_workspace/adr/` exist. Create only missing skeleton files (`board.md`,
  `status.md`, `progress.md`) using the templates in `references/hub-and-memory.md`; **never
  overwrite** existing hub files—resume from them instead.
- **`.gitignore` reminder (git repos only):** If inside a git repo and `.ai_workspace/` is not
  ignored, remind the user to add `.ai_workspace/` to `.gitignore`; never edit `.gitignore`
  without confirmation. Skip this check outside a git repo.
- **Shared instruction spine (explicit opt-in only):** Only if the user explicitly opted in during
  the Setup Gate (or explicitly asked), create missing `AGENTS.md` and thin pointer files
  (`CLAUDE.md`, `GEMINI.md`) from `references/hub-and-memory.md`. **Never overwrite** any existing
  `AGENTS.md`, `CLAUDE.md`, or `GEMINI.md`.
- **Troubleshooting vault (lazy creation):** Do not create `<project>/memory_vault/troubleshooting/`
  during init. Create the vault folder only in Stage 5 when recording a real pitfall note, at the
  path the user confirmed.

## 2. Central Blackboard Hub (`.ai_workspace/`) & Single-Writer Rule

Why a hub instead of CLIs messaging each other: peer-to-peer channels grow as N(N-1)/2, each
CLI drags the others' context into its window, and parallel writers race on shared files. A
hub keeps one source of truth on disk, and each CLI sees only a compact handoff.

- The host agent is the **Conductor (single writer)**. Only you write `board.md`, `status.md`,
  `progress.md`, `context_summary.md`, `acceptance_criteria.md`, and `adr/NNNN-<slug>.md`.
- Delegated CLIs return structured text. They never edit hub files.
- Dispatch loop: write to the hub -> invoke the stage CLI with a handoff -> record the
  returned result in the hub.
- **State vs. deliverables:** `.ai_workspace/` holds local working state (board, status, progress
  ledger, handoff context, working ADRs); durable human-facing deliverables (source code, project
  docs, published ADRs) live in `docs/` and source directories.
- **Compaction & resume rule:** chat history can be compacted or lost across sessions. When
  resuming a task or after context compaction, trust `.ai_workspace/progress.md`,
  `.ai_workspace/status.md`, and (when in a git repo) `git log --oneline -n 10` over chat memory.
- Layout, init checklist, `AGENTS.md` spine, `progress.md` ledger, `board.md` template, and
  budgets: `references/hub-and-memory.md`.

## 3. 4-Tier Autonomy Policy & Safety Guardrails

Ask the user for a tier during Stage 0 Preflight if they have not named one. Use `default` if they
do not answer.

| Tier             | Planned pauses                                                        |
|------------------|-----------------------------------------------------------------------|
| `request_review` | 4: after research, after plan, after build, before finalize           |
| `default`        | 1: after plan (the Plan Gate)                                         |
| `auto`           | 0 planned pauses. Still writes acceptance criteria and an ADR         |
| `turbo`          | `auto`, plus auto-edit permission on the `claude` build step          |

`turbo` details: the reference implementation runs `claude` with `--permission-mode auto` and
blocks `git commit`, `git push`, `git merge`, and `git -C` through `--disallowedTools`. Treat
this as **best-effort, verified for `claude` only**. If the builder is any other CLI, run it
in its standard permission mode and warn the user that turbo permissions did not apply.

Safety gates that stay active in **every** tier:
- **Permission denial:** pause and ask the user. Never silently widen permissions.
- **Review loop limit:** default max 3 failed reviews, then the Review Limit Gate.
- **CLI error or quota:** save state, ask the user, switch at most 2 times (see section 5).

**Hard rule:** never run `git commit`, `git push`, `git merge`, or create a PR unless the user
explicitly tells you to in chat. Tell delegated builders the same thing in their handoff.

## 4. 5-Stage Workflow

### Stage 1 - `research` (read-only)
1. Search the user's troubleshooting vault (`memory_vault/troubleshooting/*.md`) for notes
   matching the request. If the vault path was not already set or skipped in the Setup Gate, ask
   the user (in `auto`/`turbo`, check only the default path if present and skip asking) and remind
   them to add it to `.gitignore` if it lives inside the project. Read only the `Title` and `Fix`
   of relevant hits.
2. Read existing `.ai_workspace/` files (`progress.md`, `status.md`, `context_summary.md`,
   `acceptance_criteria.md`, and ADR titles) plus `git log --oneline -n 10` (if in a git repo)
   within the budgets in `references/hub-and-memory.md`. Skip anything empty or absent.
3. Inspect the codebase. Prefer explicit file lists over open-ended exploration.
4. Write **Handoff #1** (4-part template in `references/hub-and-memory.md`).
5. `request_review` only: pause and show the findings.

### Stage 2 - `plan` (read-only)
1. Produce a "why"-first plan: summary, why, alternatives with pros and cons, verifiable
   acceptance criteria, and an ADR draft. Schemas: `references/output-schemas.md`.
2. **Plan Gate** (`default`, `request_review`, plus `auto`/`turbo` whenever acceptance criteria
   are empty): present the plan as a **structured decision card** (1-line summary, why, a
   pros/cons comparison table of alternatives with the recommended option marked, verifiable
   acceptance criteria, and explicit choices: `approve`, `revise`, or `cancel`). Template:
   `references/output-schemas.md`.
3. On approval, including implicit approval in `auto` and `turbo`:
   - record a pre-build snapshot with read-only commands: `git rev-parse HEAD` and
     `git status --short` (skip this if the folder is not a git repo, and say so);
   - write `acceptance_criteria.md` and `adr/NNNN-<slug>.md`, update `board.md`, and append the
     approved decision + snapshot hash (or `non-git`) to `progress.md`;
   - build **Handoff #2** for the builder.

### Stage 3 - `build` (scoped write)
- Implement strictly against Handoff #2 and touch only the files listed as owned in `board.md`.
- On a permission denial: pause and ask the user. Re-run only after explicit approval,
  widening permissions as narrowly as the target CLI supports (`references/cli-adapters.md`
  documents the verified behavior and limits).
- On a same-CLI retry, reuse that CLI's `session_id` (`claude --resume <id>`) so it does not
  rebuild its context from scratch. Support for this exists in the adapters; any cache savings
  are an expected benefit, not something this skill measures.
- `request_review` only: pause after build.

### Stage 4 - `review` (read-only, cross-model preferred)
- Use a different model or CLI than the builder when one is available. A model reviewing its
  own output tends to approve it.
- Check every acceptance criterion 1:1 against the actual code and tests. Reading code is
  required. Running the test suite is allowed only if the reviewer slot has shell access.
- Output `{"passed": true|false, "issues": [...]}`. Anything not exactly `true` counts as failed.
- On failure, send the issues back to build as a new handoff, up to the loop limit (default 3).
- At the limit, open the **Review Limit Gate** and offer: `rollback`, `retry`, `accept`,
  `cancel`. `rollback` is destructive, and a git rollback does not delete newly created
  untracked files. List both the files that would be reverted and the new untracked files that
  would remain, and run it only after explicit confirmation.

### Stage 5 - `finalize`
1. Update `board.md`, `status.md`, and `context_summary.md`, and append the final verdict (plus
   commit hash if the user later commits) to `progress.md`.
2. If a real pitfall was solved, optionally record a 4-section troubleshooting note
   (Symptom, Root Cause, Fix, Prevention) in the user's confirmed troubleshooting vault
   (`memory_vault/troubleshooting/`, creating the folder only now if it does not yet exist),
   titled so Stage 1 can find it by `Title`.
3. Report a **structured final summary** using the template in `references/output-schemas.md`:
   - **Verdict & changes:** 1-line outcome, review verdict, and list of changed files.
   - **Quantitative metrics table:** report observed counts (human pauses, review loops,
     troubleshooting hits, handoff char counts/compaction, plus CLI duration/tokens whenever
     returned by delegated CLIs). Never fabricate unavailable numbers; mark them `N/A`.
   - **Caveats & next choices:** anything unresolved, plus explicit next actions (for example,
     whether to commit).

### User-Facing Gate Rule (applies to every pause)
Never dump raw logs or unstructured walls of text when asking the user to decide. Every gate
(`setup`, `research`, `plan`, `permission`, `review_limit`, `cli_fallback`, `final`) must state:
1. Why the workflow paused (1 sentence).
2. A concise comparison table of options (pros/cons, recommended option marked) whenever
   trade-offs exist.
3. Short, unambiguous reply keywords (for example `approve` / `revise` / `cancel`).

## 5. Token, Context & Quota-Fallback Discipline

- **Slim read-only calls.** For read-only delegated Claude calls the reference implementation
  uses `claude --safe-mode --tools Read,Glob,Grep`, which drops global plugins, hooks, and
  unused tool schemas. Pass explicit file lists up front instead of letting the CLI explore.
- **No raw transcripts across stages.** Pass the 4-part handoff. Cap the previous-stage
  result at about 1,500 characters and list changed files separately.
- **Quota, auth, or timeout failures** (rate limit or HTTP 429, auth or HTTP 401/403, timeout):
  1. Save current state to `.ai_workspace/` (`status.md`, `progress.md`, and the pending handoff).
  2. Pause and ask the user before switching that stage to another CLI.
  3. On approval, **clear the failed CLI's `--model` and `session_id`**. Neither is valid on a
     different CLI. Then re-run the stage from its handoff.
  4. Allow at most **2 switches** per task. After that, stop and report.
- Be transparent: a switch restarts that stage from the handoff. Working-tree files stay
  intact, but the new CLI does not inherit the old CLI's conversation.
- There is no automatic live MCP syncing between CLIs and no session transfer between
  different CLIs. Anything one CLI knows reaches another only through the hub and handoffs.
- Any other failure (unknown error, bad exit code): do not fall back. Report it to the user.

## 6. Bundled References (load on demand)

| File                              | Read it when you need...                                          |
|-----------------------------------|-------------------------------------------------------------------|
| `references/cli-adapters.md`      | CLI discovery, runnable flags for major CLIs, adapter contract, fallback checklist |
| `references/role-benchmarks.md`   | Which benchmark dimensions to check when assigning models to each of the 4 roles   |
| `references/hub-and-memory.md`    | Hub layout, idempotent init, `AGENTS.md` spine, `progress.md`, state/docs split, budgets |
| `references/output-schemas.md`    | Plan/review JSON, user gate/report templates, ADR & pitfall templates              |
| `references/optional-backend.md`  | The optional Python backend (nothing here requires it)                             |
