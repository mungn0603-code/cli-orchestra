# cli-orchestra

[![M8ven Verified](https://m8ven.ai/badge/mcp/mungn0603-code/cli-orchestra?variant=verified)](https://m8ven.ai/mcp/mungn0603-code/cli-orchestra?s=readme)

> **English** | [한국어](README.ko.md)

**Stop copy-pasting between AI windows. Let the AI CLIs you already pay for work together as a disciplined team — with zero extra API billing.**

`cli-orchestra` splits multi-step coding work into four clear roles — **Researcher, Planner, Builder, and Reviewer** — coordinated through a tiny Markdown workspace (`.ai_workspace/`) inside your project. Instead of dumping long chat transcripts across sessions, each AI passes a short, structured handoff, and only pauses to ask you when it actually matters (plan approval, extra permissions, or hitting a quota limit).

It is a zero-dependency **Agent Skill** that installs with one command into Claude Code and other AI tools. Whenever you want stricter code-enforced state machines and restartable checkpoints, plug into the optional **Python backend**.

| Zero Extra API Cost | -50% Human Handoffs | 92 Automated Tests |
| :---: | :---: | :---: |
| Uses your existing CLI subscriptions | 6 pauses → 3 pauses | `ruff` 0 issues, MIT |

<p align="center">
  <img src="docs/assets/plan-gate-demo.png" alt="cli-orchestra Plan Gate decision card showing the why, alternatives comparison table, and pass/fail acceptance criteria before any file is edited" width="900" />
</p>
<p align="center">
  <em>Plan Gate before any code edit: "why", trade-off alternatives, and pass/fail acceptance criteria verified later by a different model family.</em>
</p>

---

## Why `cli-orchestra`?

Most orchestration frameworks assume **pay-as-you-go API keys** (paying twice when you already subscribe to Claude, Google AI Pro, or ChatGPT). Even existing CLI-based orchestration skills usually stop at **task routing and quota fallback** — splitting prompts across terminals, then forgetting everything once a run ends.

`cli-orchestra` includes subscription routing and quota fallback as a baseline, then combines **three mechanisms that make code quality compound over time**:

1. **"Why"-First Pre-Research & Plan Gate:** Never codes blind. Before editing a single file, it checks past troubleshooting notes and your codebase, then shows a structured trade-off table ("why", alternatives, verifiable acceptance criteria) for approval.
2. **Cross-Model Review & Troubleshooting Memory Loop:** A **different model family** checks the diff 1:1 against approved criteria (so a builder never rubber-stamps its own code). Real pitfalls are saved as structured notes and automatically surfaced at the start of future tasks.
3. **4-Tier Autonomy with Non-Negotiable Guardrails:** Dial human control from step-by-step approval (`request_review`) to zero-pause execution (`auto` / `turbo`), while keeping hard guardrails active in every tier (no silent permission widening, no unauthorized `git commit`/`push`/`merge`).

| Dimension | Pay-per-token Orchestrators | Typical CLI Routing Skills | **`cli-orchestra`** |
| :--- | :--- | :--- | :--- |
| **Cost & Setup** | Extra API billing + runtime setup | Subscription CLIs + routing scripts | **Zero extra API cost · zero dependencies** (pure Markdown skill) |
| **Before Coding** | Jumps straight to generation | Splits and dispatches tasks | **"Why"-first research + trade-off card + Plan Gate** |
| **Review & Learning** | Same model grades its own work; context resets | Quota fallback only; repeats past mistakes | **Cross-family review + troubleshooting notes fed into future runs** |
| **Human Control** | All-manual or unchecked autonomy | Fixed execution flow | **4 autonomy tiers** (`request_review` → `turbo`) + hard git/permission safety |
| **Context Hygiene** | Raw transcripts burn token budgets | Manual/verbose handoffs | **1 Conductor hub (`.ai_workspace/`) + 4-part handoff (≤ 1,500 chars)** |

---

## How It Works

```mermaid
flowchart LR
    Req["Your Request"] --> R["1. Research<br/>(read-only)"]
    R --> P["2. Plan<br/>(read-only)"]
    P --> G{"Plan Gate<br/>Approve / Revise"}
    G -- "Revise" --> P
    G -- "Approve" --> B["3. Build<br/>(scoped write)"]
    B --> V["4. Review<br/>(read-only, other model)"]
    V -- "Issues found" --> B
    V -- "Passed" --> F["5. Finalize<br/>Update notes & summary"]
    F -. "Pitfall notes feed next run" .-> R
```

### 4 Pluggable Role Slots

You can plug in 2, 3, or 4 CLIs — or run all four roles sequentially inside a single agent with strict read/write boundaries. At startup (**Stage 0 Preflight**), the skill automatically detects installed CLIs (`claude`, `agy`, `codex`, `gemini`, `copilot`, `opencode`, `cursor-agent`) and proposes a benchmark-grounded 4-role roster tailored to whatever AI mix you have (see `references/role-benchmarks.md`).

| Role | Access | Job | Verified Reference Pairing |
| :--- | :--- | :--- | :--- |
| **Researcher** | Read-only | Gather codebase facts and check past troubleshooting notes | `agy` (Antigravity CLI) |
| **Planner** | Read-only | Draft a "why"-first plan, alternatives, acceptance criteria, and ADR | `claude` (Claude Code) |
| **Builder** | Scoped write | Implement strictly what was approved in the plan | `claude` (Claude Code) |
| **Reviewer** | Read-only | Verify every acceptance criterion against actual code (never the same model if possible) | `agy` (Antigravity CLI) |

### What Lives in `.ai_workspace/`

Instead of messy peer-to-peer AI chatter (`N(N-1)/2` channels), only the Conductor writes to a small shared folder in your project:

```markdown
# .ai_workspace/board.md (example)

| ID  | Role       | Assigned CLI | Owned Files                 | Depends On | Status      |
|-----|------------|--------------|-----------------------------|------------|-------------|
| T01 | researcher | agy          | (read-only)                 | -          | done        |
| T02 | planner    | claude       | (read-only)                 | T01        | done        |
| T03 | builder    | claude       | src/auth/**, tests/auth/**  | T02        | in_progress |
| T04 | reviewer   | agy          | (read-only)                 | T03        | blocked     |
```

Alongside `board.md`, the hub keeps `status.md`, `context_summary.md`, `acceptance_criteria.md`, and `adr/NNNN-*.md` — plain Markdown files you can read or edit anytime (including in Obsidian).

### What You Actually See (Structured Choices & Numbers)

When `cli-orchestra` pauses for your input or finishes a run, it does not dump a wall of text. You get a **structured decision card** so you can compare options and pick in seconds, followed by a **quantitative report** at the end.

**1) At the Plan Gate — compare options and pick:**
```text
[Plan Approval]
- Summary: Add a login rate limiter so repeated failures are temporarily blocked.
- Why: Stops brute-force attempts without introducing new infrastructure.
- Alternatives:
  | Option              | Pros                           | Cons                                    |
  | In-process counter  | Zero new dependencies, simple  | Resets on restart, single-instance only |
  | Redis rate limiter  | Persistent, multi-instance     | Extra service to deploy and secure      |
- Acceptance criteria:
  1. 6th failed login within 10 min returns HTTP 429
  2. Successful login resets the counter
  3. Unit tests cover both cases and pass
- Your choice: [Approve & Build] / [Revise with feedback] / [Cancel]
```

**2) At Completion — review real numbers:**
```text
[Result: Completed · Review Passed]
- CLI duration: 84,161 ms   | Tokens (cache excluded): 32,225
- Human pauses: 3           | Past pitfall notes matched: 1
- Handoff compaction: 4,482 chars → 2,942 chars (-34.4%)
```

---

## When a CLI Hits Its Limit

When a subscription CLI runs out of quota, the skill saves its state to `.ai_workspace/` and stops. It asks before switching to another AI, and even a new chat can continue from that folder alone.

<p align="center">
  <img src="docs/assets/handoff-demo.png" alt="Simulation: agy hits its usage limit and stops, then a new Claude Code chat reads the files left in the workspace folder and continues to the plan" width="900" />
</p>

- **Replies at the limit:** `switch: claude` (continue with another AI) · `wait` (until it resets) · `cancel`
- **Coming back later:** open the same folder and say "continue with cli-orchestra".
- **Update:** `npx skills update cli-orchestra`. After an update, the next run drops the old rules and reads the new documents.
- **What does not carry over:** the conversation with the previous AI. Only the saved files do.

---

## What Changed in Each Version

- **0.2.0 — lighter:** about 35% fewer input tokens than 0.1.0 on average (two small tasks, `claude` only, single runs overlap).
- **0.2.1 — easier and safer:** at a usage limit you choose switch, wait, or cancel. If your code or the skill changed, old summaries are re-read instead of trusted. The first plan tells you the install works. Tokens did not fall further versus 0.2.0.

Test conditions are in items 4 and 5 of the measured results below.

---

## Quick Start

### Option A: Agent Skill (Recommended)

Eight Markdown files and a `LICENSE`. No scripts, no database.

#### First: why does it need permissions?

1. **What it does:** instructions that keep your AI to research → plan → approval → build → review.
2. **Why:** the terminal runs your installed AI CLIs and tests; file access writes the code you approved and `.ai_workspace/`; the network is used by each AI CLI to reach its own provider.
3. **What it does not do:** it sends nothing to the author, and it does not commit, push, or widen permissions unless you say so. The provider of each AI you assign does receive the task and parts of your code.
4. **How to check after installing:** in the same folder, `grep -rnE "https?://|curl|wget" .claude/skills/cli-orchestra` prints one line, the repository address. `git status` shows which files changed.

These are instructions, so an AI can still break them. The one limit enforced by code is the block on Git writes in `claude` build calls. Back up important repositories first. The `skills` installer sends its own install statistics; `--no-telemetry` turns that off.

#### 1. Install and check

Run this in a terminal in your project folder. It needs Node.js 22.20 or later (check with `node -v`).

```bash
npx skills add mungn0603-code/cli-orchestra
```

| Check | Run (Claude Code) | What you should see |
| :--- | :--- | :--- |
| ① Installed | Terminal: `npx skills list` (add `-g` for a global install) | `cli-orchestra` |
| ② Loaded | New chat: `/skills` | `cli-orchestra` in the list |
| ③ Approved | Chat: `/permissions` | No rule is needed in advance. Only what you allowed with "don't ask again" appears |
| ④ Working now | The **first-run prompt** below | A plan with pass/fail criteria |

In other AI tools, checks ① and ④ are enough.

#### 2. First run: seeing the plan is success

Paste this into a new chat. One AI is enough.

```text
Run this with the cli-orchestra skill. One AI (single-agent), default mode.
Request: pick one function in this project that has no test and add a test for it.
Stop after showing the plan and acceptance criteria. Do not edit project files before I approve.
```

If the plan appeared, setup is done. Reply `approve` to build it or `cancel` to stop.

> **Where did you get stuck? One line is enough.** [Leave a first-run note](https://github.com/mungn0603-code/cli-orchestra/issues/new?template=first-run.yml) (needs a GitHub account)
>
> `Environment:` Windows 11, Claude Code 2.1.355 · `Task given:` add one test · `Stuck at:` nowhere
>
> 1–2 installs, counted from marketplace downloads · no first-run notes yet; the first one will be posted as written. (2026-12-22)

#### 3. If you get stuck

| Symptom | Fix |
| :--- | :--- |
| `npx` is not found, or a Node version error appears | Install [Node.js](https://nodejs.org) 22.20 or later and open a new terminal |
| ① prints `No project skills found` | Run it again in the project folder where you installed the skill. For a global install, use `npx skills list -g` |
| ② does not list the skill | Fully restart your AI tool in that folder and open a new chat |
| ④ answers without a plan | Start the request with `Run this with the cli-orchestra skill` and send it in a new chat |
| A login error appears | Open that AI CLI in a terminal, log in, and send the request again |
| A usage limit is reached | Reply `switch: <another AI>`, `wait`, or `cancel`. [Details](#when-a-cli-hits-its-limit) |

Still stuck? [Leave one line about where](https://github.com/mungn0603-code/cli-orchestra/issues/new?template=first-run.yml).

#### 4. Supported scope and removal

**Supported CLIs and versions checked**

| CLI | Versions checked | How far it was checked |
| :--- | :--- | :--- |
| `claude` | 2.1.337 · 2.1.355 | All 5 stages (Python engine) · plan shown with skill 0.2.1 |
| `agy` | 1.5.25 · 1.5.28 | All 5 stages (Python engine). Not checked since skill 0.2 |
| `copilot` | Not recorded | Options checked with `--help` only |
| `codex` · `opencode` · `cursor-agent` | None | Official docs only. `--help` is checked before the first call |
| `gemini` | 0.73.0 | Refuses to run on personal subscription accounts. Use `agy` |

**Expected output** (shortened and translated from a real run of the first-run prompt)

```text
### Plan Approval Needed
- Summary: Add tests for parse_price in shop.py.
| Option | Pros | Cons |
| A. Valid + invalid input (recommended) | Covers error behavior | Locks in the current ValueError |
| B. Valid input only | Shortest | Misses changes in error behavior |
Acceptance criteria: 1. "12,300원" -> 12300 ...  2. "무료" raises ValueError ...
Commands this approval allows: python3 -m pytest -q
Reply with one choice: approve · revise: <feedback> · cancel
```

**Expected time**

| Step | Measured | Conditions |
| :--- | :--- | :--- |
| Install | About 2 s | Linux, `skills` 1.12.2, one run. The first `npx` download takes longer |
| To the first plan | 25–26 s | Two-file repo, Claude Code 2.1.355, two runs. Time spent answering prompts excluded |
| All 5 stages | 76–109 s | Adding one function, Python engine, one run per mode |

Larger repositories take longer.

**Not supported**

- Web chats that cannot read and write files
- Switching to another AI without asking, or moving a conversation between CLIs
- Using a CLI you have no subscription for
- One-line edits and simple questions (asking your AI directly is faster)

**Where context is stored, and how to delete it**

Progress is stored only in `.ai_workspace/` in your project. Deleting it means a run can no longer be resumed; your code stays.

```bash
rm -rf .ai_workspace                 # delete progress (macOS / Linux)
npx skills remove cli-orchestra      # remove the skill
```

```powershell
Remove-Item -Recurse -Force .ai_workspace   # delete progress (Windows)
```

If you agreed to save a troubleshooting note, delete the folder you chose (`memory_vault/troubleshooting/`) separately.

#### 5. Why skills.sh shows a Snyk Warn (checked 2026-12-22)

1. **The warning:** three medium findings: reading outside web content (W011), downloading outside code (W012), and changing system settings (W013).
2. **The cause:** the December 11 version told the AI to check benchmark web pages, `git clone` and `pip install` the optional engine, create `AGENTS.md`, and run a Git rollback. All of these were removed on December 18, but skills.sh still shows the December 11 scan. There is no rescan result yet.
3. **Other scans:** Socket Pass · Gen Agent Trust Hub Pass · Agensi passed. These also cover the version from around December 11. Gen passed it while noting that it runs local CLIs and reads project files.
4. **Check it yourself:** read the [Snyk](https://www.skills.sh/mungn0603-code/cli-orchestra/cli-orchestra/security/snyk), [Socket](https://www.skills.sh/mungn0603-code/cli-orchestra/cli-orchestra/security/socket), and [Gen](https://www.skills.sh/mungn0603-code/cli-orchestra/cli-orchestra/security/agent-trust-hub) reports, or run `grep -rnE "git clone|pip install|AGENTS.md" .claude/skills/cli-orchestra`. It should print only two lines, both saying not to create `AGENTS.md`.

<details>
<summary>Other ways to install (Claude Code plugin · manual copy)</summary>

**Claude Code plugin marketplace**

```text
/plugin marketplace add mungn0603-code/cli-orchestra
/plugin install cli-orchestra@cli-orchestra
```

**Manual copy** (from a downloaded copy of this repository)

```bash
cp -r skills/cli-orchestra ~/.claude/skills/cli-orchestra
```

```powershell
Copy-Item -Recurse skills\cli-orchestra "$env:USERPROFILE\.claude\skills\cli-orchestra"
```

</details>

> New to terminals? Start with the [Non-Developer Guide (Korean)](docs/guides/non-developer-guide.md).

---

### Option B: Optional Python Backend (Deterministic Engine + No-Subscription Demo)

Want code-enforced checkpoints, restart recovery, SSE streaming, or a local demo without any AI subscription? Run the optional Python engine (Python 3.12+).

```bash
pip install -e ".[dev]"

# Run the automated test suite (no real CLI calls)
pytest -q -m "not live"

# Start the local API server (127.0.0.1 only, opens Swagger docs with a one-time token)
python -m backend.app
```

**Try it without any CLI subscription (`FakeRunner` demo mode):**
Set `CLI_ORCHESTRA_FAKE=1` (or pass `"fake": true` to `POST /runs`) to replay the entire 5-stage pipeline, approval gates, and rollback flow deterministically.

---

## 4 Autonomy Modes & Built-In Guardrails

Pick how closely you want to supervise each run. If you don't specify one, `default` is used.

| Mode | Planned Pauses | Best For |
| :--- | :--- | :--- |
| `request_review` | **4 pauses** — after research, plan, build, and before finalize | First-time runs or high-stakes changes |
| `default` *(recommended)* | **1 pause** — Plan Gate only | Everyday feature work |
| `auto` | **0 planned pauses** — still writes acceptance criteria & ADR | Routine tasks you trust |
| `turbo` | `auto` + wider `claude` build permissions (`--permission-mode auto`) *(best-effort, `claude` only)* | Fast isolated experiments (not recommended for sensitive repos) |

**Safety guardrails that stay on in every mode:**
- **Never commits or pushes on its own:** `git commit`, `git push`, `git merge`, and PR creation are blocked unless you explicitly ask in chat (and `turbo` adds `--disallowedTools` git-write blocks plus post-build `HEAD` detection).
- **Empty plan protection:** Even in `auto`/`turbo`, if a plan has no verifiable acceptance criteria, the backend pauses and asks you instead of blindly coding.
- **Pre-build Git snapshot:** Captures your repo state before any code changes so you can inspect diffs or roll back selectively (newly created untracked files are never auto-deleted).
- **Clean quota fallback:** On rate-limit, auth, or timeout errors, state is saved to disk, stale `--model` and `session_id` values are cleared, and you approve before switching to another CLI (max 2 switches).

---

## Measured Results (What We Actually Ran)

We didn't rely on mocked tests alone. We ran two real-world verifications:

1. **Live 2-CLI 5-stage run (`claude` 2.1.337 + `agy` 1.5.25, `default` mode):** In an isolated Git repo (`calc.py` + `test_calc.py`), we asked `cli-orchestra` to add a `multiply(a, b)` function with unit tests (`test_multiply`). Running it live exposed two real CLI bugs (a `Bash` permission loop and a silent empty response in `agy` read-only mode). Fixing both cut human pauses by **50%**:

| Metric | Before Fixes (Run #1) | After Fixes (Run #3) | Impact |
| :--- | :---: | :---: | :---: |
| Final verdict | Failed review (`accepted_with_issues`) | **Completed · Review passed** (`pytest` 2/2) | Full 5-stage pass |
| Human pauses | 6 | **3** | **-50%** |
| Handoff compaction | — | 4,482 → **2,942 chars** | **34.4% smaller** |
| Past pitfall reuse | — | **1 troubleshooting note matched** | Prevented repeat issue |

2. **All 4 autonomy modes live benchmark (`claude` 2.1.337 + `agy` 1.5.28, same task):** Every mode passed all 5 stages, passed cross-model review on the first try, passed independent `pytest` (`2/2`), kept `git HEAD` untouched (zero accidental commits), and compressed handoffs by **37.8–41.6%**:

| Mode | Human Pauses (Gates + Perms) | Wall Time (CLI Sum) | Tokens (cache excluded) | Handoff Compaction | Verdict & Git Safety |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `request_review` | **6** (4 + 2) | 90.4s (71.8s) | 27,737 | 39.4% | Passed · 0 commits |
| `default` *(recommended)* | **3** (1 + 2) | 101.8s (83.3s) | **22,615** | **41.6%** | Passed · 0 commits |
| `auto` | **2** (0 + 2) | 108.7s (83.8s) | 33,330 | 37.8% | Passed · 0 commits |
| `turbo` | **0** (0 + 0) | **75.7s** (58.8s) | 37,925 | 39.4% | Passed · 0 commits |

3. **Skill dry-runs & automated suite:** Tested 2 scenarios against the Markdown skill (`3-CLI` role split with `agy` + `claude` + `codex` in 11.6s, and an HTTP 429 quota-limit switch clearing stale model/session in 7.8s), plus **92 automated tests passing** and `ruff` 0 issues.

4. **Skill 0.2.0 vs the previous skill (`claude` only):** On two small Python tasks that were not used to tune the skill, input tokens including cache fell by about **35%** on average (673K → 437K per run; 6 runs before, 12 after). Single runs overlap (before 564K to 905K, after 330K to 692K). Hidden answer checks were similar, not proven equal: 5 of 6 runs were perfect before, 9 of 12 after, and every miss was the same ambiguous input check. `agy` was not part of this measurement.

5. **Skill 0.2.1 vs 0.2.0:** Three small tasks, 9 runs per version. Input tokens **did not fall** (334K → 353K on average, ranges overlap). All 18 runs passed hidden tests, and none edited project files before approval. [Record (Korean)](docs/research/05-progressive-disclosure.md)

*Token note: token counts in item 2 leave out cached input, so they understate real usage. An earlier "-38.4% tokens" claim was removed for the same reason.*

*Scope note: The live benchmarks are from isolated runs of a small coding task. Full step-by-step evidence is in [02 Live E2E](docs/research/02-live-e2e-verification.md), [03 Skill Dry-Run](docs/research/03-skill-dry-run.md), and [04 4-Mode Benchmark](docs/research/04-autonomy-modes-benchmark.md).*

---

## Documentation Map

Pick where to start based on what you need:

| If you want to... | Read this |
| :--- | :--- |
| **Use the skill right away** | [skills/cli-orchestra/SKILL.md](skills/cli-orchestra/SKILL.md) (and `references/` inside) |
| **Follow a beginner-friendly guide (Korean)** | [docs/guides/non-developer-guide.md](docs/guides/non-developer-guide.md) |
| **Understand the current architecture & APIs** | [docs/architecture.md](docs/architecture.md) |
| **See every design decision & why we made it** | [Decision Records Index (ADR 0001–0007)](docs/adr/README.md) |
| **Read the full engineering case study** | [docs/portfolio-case-study.md](docs/portfolio-case-study.md) |
| **Check raw benchmarks & verification logs** | [01 Technical Evidence](docs/research/01-technical-evidence.md) · [02 Live E2E](docs/research/02-live-e2e-verification.md) · [03 Skill Dry-Run](docs/research/03-skill-dry-run.md) · [04 4-Mode Benchmark](docs/research/04-autonomy-modes-benchmark.md) · [05 Progressive Disclosure (Korean)](docs/research/05-progressive-disclosure.md) |
| **Browse early design drafts (archived)** | [docs/archive/](docs/archive/design-blueprint.md) |

---

## Honest Limits & Roadmap

- **Verified CLIs:** Only `claude` and `agy` are live end-to-end tested. `copilot` flags are locally `--help`-verified, and `codex`, `gemini`, `opencode`, and `cursor-agent` ship as official-docs playbooks (plus a Bring-Your-Own-CLI template in `skills/cli-orchestra/references/cli-adapters.md`) with a mandatory `<cli> --help` check before first invocation.
- **Single-writer memory vs. MCP:** The pipeline writes directly through a single-writer Python `MemoryStore` for consistency. The standalone stdio MCP server (`mcp_server/`) is implemented and unit-tested as an optional add-on.
- **No web UI (yet):** A local web dashboard is intentionally deferred (`Later`) in favor of zero-install chat-native usage.

**Progress:**
- [x] **Stage 0–3:** CLI adapters (`claude`, `agy`, `FakeRunner`), standalone MCP memory server, 12-node LangGraph pipeline, FastAPI + SSE server, 4-tier autonomy, GitHub Actions CI
- [x] **Stage 4:** Zero-dependency Agent Skill (`skills/cli-orchestra/`), live 2-CLI E2E verification, dry-run & security audit
- [ ] **Stage 5:** Live-verify 3+ CLI hub collaboration (e.g., adding `codex`), role-team & critique modes
- [ ] **Later:** Optional local web dashboard UI

---

## License

[MIT License](LICENSE)
