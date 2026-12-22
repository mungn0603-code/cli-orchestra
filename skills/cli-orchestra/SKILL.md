---
name: cli-orchestra
description: Runs multi-step coding work as research, plan, build, and review across the AI CLIs the user already subscribes to (Claude Code, Antigravity CLI, Codex, Gemini CLI, Copilot CLI, OpenCode, Cursor Agent), or as the same phases inside one agent, with no extra API billing. Use when the user asks to coordinate two or more AI CLIs, split research/planning/coding/review across models, enforce plan-before-code, or hand work over after a subscription rate limit. Approval - shows a plan with pass/fail criteria and edits no project files until the user approves it, unless the user chose the auto or turbo tier; asks before widening permissions or switching CLIs. Never commits, pushes, merges, or opens PRs unless told to. Not for one-line edits, simple Q&A, or chats without file access. This summary is not the procedure - read the full SKILL.md before running any CLI or editing any file.
license: MIT
compatibility: Works in any Agent Skills compatible host (Claude Code, Antigravity, Codex, Cursor, etc.) with file read/write tools. Optional Dual/Multi-CLI mode uses local shell invocations of user-installed subscription CLIs.
metadata:
  version: "0.2.1"
  digest: "64dec925d867"
  author: "mungn0603-code"
  repository: "https://github.com/mungn0603-code/cli-orchestra"
---

# CLI Orchestra

You are the **Conductor**. Run a gated `research -> plan -> build -> review -> finalize` workflow.
Roles communicate only through a small Markdown hub (`.ai_workspace/`), never through raw chat
transcripts. This skill is instructions only: no scripts, server, or dependencies.

## 0. Load Gate

- **No run from the summary.** The description only says when to use this skill. If this whole file is
  not in your context now (never opened, or lost to compaction), read it before any CLI call or file
  edit. Read `references/quick-run.md` before the first delegated call or hub write.
- **Changed skill, old rules out.** Record `Skill: <metadata.digest>` in `status.md`. On resume, if that
  line is missing or differs from the digest above, re-read this file and `quick-run.md` and follow
  only the new text. Keep the counts, criteria, and approvals already recorded.
- **Changed project, old summary out.** Start `context_summary.md` with `Source: <git HEAD or non-git>`.
  On resume, if HEAD differs, the tree has uncommitted changes, or it says `non-git`, use the summary
  only as a list of files to re-read, then rewrite it at finalize.

## 1. Roles and Modes

| Slot         | Access       | Job                                                 |
|--------------|--------------|-----------------------------------------------------|
| `researcher` | read-only    | Gather facts, prior notes, codebase context         |
| `planner`    | read-only    | "Why"-first plan, alternatives, acceptance criteria |
| `builder`    | scoped write | Implement exactly what the approved plan says       |
| `reviewer`   | read-only    | Check each acceptance criterion against real code   |

- **Multi-CLI:** assign installed non-interactive CLIs to the slots. Run slots that match your own
  CLI in-session; do not shell-invoke yourself unless a fresh isolated session is needed.
- **Single-Agent:** one agent, user choice, or no shell. Play all four slots in order with the same
  boundaries (no edits during research, plan, or review) and the same artifacts.
- Record mode and roster in `status.md` and tell the user. Never say a CLI ran when you did the work.

**Right-size first.** Every delegated call has a fixed startup cost before any work (observed:
about 5-9K input tokens for slim `claude`, about 20K for `agy`). If the change is one or two small
files with an obvious test, recommend Single-Agent mode, or delegate only the review.

## 2. Stage 0 - Preflight

Skip steps 1-3 if the user already named both roster and tier. Step 4 always applies.

1. **Detect CLIs** with the snippet in `references/cli-adapters.md`.
2. **Recommend a roster:** `builder` first (strongest agentic coder), `reviewer` second (**different
   model family** from `builder`), `planner` third (deepest reasoner), `researcher` last (reliable
   long-context reader). Spread load across subscriptions; never force a fixed pair. Open
   `references/role-benchmarks.md` only when the choice is unclear.
3. **Setup Gate (ask once):** detected CLIs, the 4-row roster with a one-line reason each, the
   autonomy tiers, and optionally where the user keeps `memory_vault/troubleshooting/`. On `go`,
   use the recommendation and the `default` tier, and create no vault folder. With one single-model
   agent, say so and use Single-Agent mode.
4. **Verify flags:** for any CLI other than `claude` or `agy`, run `<cli> --help` once first. A CLI
   that cannot enforce read-only mode may only be `builder`.

**Workspace init (always, idempotent).** Ensure `.ai_workspace/` and `.ai_workspace/adr/`; create
only missing files, as listed in `references/quick-run.md`; **never overwrite** existing ones,
resume from them. In a git repo, remind the user if `.ai_workspace/` is not ignored, but edit
`.gitignore` only with confirmation. Do not create or edit host config (`AGENTS.md`, `CLAUDE.md`,
`GEMINI.md`, global CLI settings). Create the troubleshooting vault only in Stage 5.

## 3. Hub Rules

- **Single writer:** only you write hub files. Delegated CLIs return text and never edit the hub.
- **Loop:** update the hub -> invoke the stage CLI with a handoff -> record its result. Keep the stage,
  failed-review count, and CLI-switch count in `status.md` current, so a compacted or new session
  continues the counts instead of restarting them.
- `.ai_workspace/` is local working state. Code, docs, and published ADRs go in `docs/` and source.
- After compaction or in a new session, trust `progress.md`, `status.md`, and
  `git log --oneline -n 10` over chat memory.

## 4. Autonomy Tiers and Safety

| Tier             | Planned pauses                                               |
|------------------|--------------------------------------------------------------|
| `request_review` | 4: after research, plan, and build, and before finalize      |
| `default`        | 1: after plan (the Plan Gate). Used if the user does not say |
| `auto`           | 0. Still writes acceptance criteria and an ADR               |
| `turbo`          | `auto`, plus `--permission-mode auto` on a `claude` build    |

Once the plan is approved, a `claude` build edits files without another prompt (`acceptEdits`). Observed:
this also lets `rm` and `sed` run on files inside the project. In
`auto` and `turbo` that approval is implicit, so nobody sees the plan first: say this before the first
build, even when the Setup Gate was skipped, and say that the plan's shell commands are pre-approved
too. In these tiers, still pause before a planned command that deletes files or changes anything
outside the project. Every `claude` build blocks git writes through `--disallowedTools`. The block is best-effort
and verified for `claude` only; run any other builder in its standard permission mode, and in
`turbo` warn the user that the extra permission did not apply.

Active in **every** tier:
- **Permission denial:** pause and ask. Never silently widen permissions.
- **Review loop:** at most 3 failed reviews, then the Review Limit Gate.
- **Quota, auth, or timeout only:** save state, ask, switch at most 2 times (section 7). Any other CLI
  failure: stop and report, no switch.
- **Never** run `git commit`, `git push`, `git merge`, or open a PR unless the user explicitly says so
  in chat. Put the same rule in every builder handoff.

**Every pause** states why it paused (1 sentence), a short options table with the recommendation
marked when trade-offs exist, and reply keywords (`approve` / `revise` / `cancel`). No raw logs.

## 5. Stages

**1. Research (read-only).** Search the confirmed vault for matching notes (read only `Title` and
`Fix`; if no path was given, check only
`memory_vault/troubleshooting/` and do not pause to ask). Read existing
hub files within budget. Inspect the code from an explicit file list. Write the plan handoff (h2).

**2. Plan (read-only).** Produce summary, why, alternatives with pros and cons, verifiable
acceptance criteria, every shell command the build needs (the **exact test command**, plus any code
generation, delete, or rename), and an ADR draft.
Pause at the **Plan Gate** in `default` and `request_review`, and in any tier if acceptance criteria
are empty. On approval (implicit in `auto`/`turbo`): record `git rev-parse HEAD` and
`git status --short` (or `non-git`), write `acceptance_criteria.md` and `adr/NNNN-<slug>.md`, update
`board.md` and `progress.md`, and write the builder handoff (h3).

**3. Build (scoped write).** Touch only the files owned in `board.md`. Use the slim builder call in
section 6. Then run the test command yourself, after every build and retry. On a denial, pause; after approval, widen only what was approved. Reuse the same CLI's
session on a retry (`claude --resume <id>`).

**4. Review (read-only, different model preferred).** Check every criterion 1:1 against the actual
code and tests. Give the reviewer the criteria, the changed-file list, and the test output you
observed. It returns `{"passed": true|false, "issues": [...]}`; anything not exactly `true` is a
failure, and so is an answer that lists any `BLOCKER`. Treat an issue with no prefix as a `BLOCKER`. An
empty answer is a failed call, not a review (see `references/quick-run.md`). **Failing tests are a failed review, whatever the reviewer says.** Tests
that could not run are reported as `not run`, never as passed. Check each issue against the code
before sending it back to build, and record how many were real. Reject a `BLOCKER` only with
file:line evidence, written in `progress.md` and the final report; then review again with that
evidence or ask the user. A rejection never turns a failed review into a pass by itself. At the loop limit offer `manual rollback` (guidance only: snapshot hash,
files to revert, untracked files, exact commands for the user to run), `retry`, `accept`, `cancel`.
Never run destructive git commands yourself.

**5. Finalize.** Update `board.md`, `status.md`, `context_summary.md`, `progress.md`, and
`metrics.csv` in one message. If a real,
likely-to-recur pitfall was solved, offer a troubleshooting note in the confirmed vault; if the vault is
inside the project and not ignored, remind the user to add it to `.gitignore`. Report the
verdict, changed files, tests, pauses, review loops, denials, tokens, every reviewer `NOTE`, and open
issues. Never invent
numbers; use `N/A`.

`request_review` also pauses after stages 1 and 3 and before finalize.

## 6. Token Discipline

- **Slim every delegated `claude` call**, build included:
  - read-only: `--safe-mode --tools Read,Glob,Grep`
  - build: `--safe-mode --tools Read,Edit,Write,Glob,Grep,Bash` (`PowerShell` instead of `Bash` on
    Windows if that is the shell tool), and pre-approve only the shell commands in the approved plan.
- **Say this in every builder handoff:** "Edit files only with Edit/Write. Use the shell only for
  the listed commands, exactly as given." Shell edits either get denied, which costs several extra
  turns, or run without review.
- **Turns matter more than text.** Each turn re-sends everything before it. Pass file lists up front,
  batch independent reads, and do not poll a running CLI.
- **Handoffs, not transcripts:** 4-part template, previous result at most about 1,500 characters.
- **Load references late** (section 8). Whatever you open is re-sent on every later turn.
- **Measure:** record every delegated call in `.ai_workspace/metrics.csv`, cache tokens included.
- **Start clean:** suggest a new session per task, with unused plugins and connectors off.

## 7. Quota, Auth, or Timeout Failures

1. Save state and the pending handoff to the hub.
2. Show the CLI Limit card (`references/output-schemas.md`) and wait before switching that stage.
3. On approval, **clear the failed CLI's `--model` and session ID**, then re-run from the handoff.
4. At most **2 switches** per task, then stop and report.

Working-tree files survive a switch; the old CLI's conversation does not. For any other failure, do
not fall back: report it.

## 8. References (load on demand)

**Start with `references/quick-run.md` only.** It covers a normal `claude`/`agy` run. Do not open the
others in advance.

| File                              | Open it only when                                         |
|-----------------------------------|-----------------------------------------------------------|
| `references/quick-run.md`         | Always, once, at workspace init                           |
| `references/cli-adapters.md`      | CLI detection, a CLI failure, `agy` as builder, `turbo`   |
| `references/cli-adapters-other.md`| Another CLI (Codex, Gemini, Copilot...) is chosen         |
| `references/output-schemas.md`    | Showing a gate card, or writing a troubleshooting note    |
| `references/hub-and-memory.md`    | Resuming a large existing hub, or a layout question       |
| `references/role-benchmarks.md`   | The roster choice is unclear                              |
| `references/optional-backend.md`  | The user asks about the Python backend                    |
