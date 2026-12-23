# Agensi listing text

Copy each block into the matching field of the listing's edit page (Creator Studio → Skills), or have an agent connected to the Agensi MCP server submit it with `update_skill`. Upload the 0.2.1 package at the same time: checked on 2026-12-22, the page still serves 0.1.0.

Agensi rules that shaped this text ([submit](https://www.agensi.io/docs/submit-from-your-agent), [updates](https://www.agensi.io/docs/updates)): no links to other websites in listing text, summary up to 300 characters, and a version number higher than the live one.

## Version and changelog

> 0.2.1

> 0.2.0, lighter: about 35% fewer input tokens than 0.1.0 on average (two small tasks, Claude Code only, single runs overlap).
>
> 0.2.1, easier and safer: at a usage limit you choose switch, wait, or cancel. If your code or the skill changed, old summaries are re-read instead of trusted. The first plan tells you the install works. Tokens did not fall further versus 0.2.0.
>
> Removed since 0.1.0: benchmark web lookups, the engine download steps, and AGENTS.md creation.

## Tagline

> Get an approved plan before any code changes, and keep going when one AI subscription hits its limit.

## What it does

- Shows a plan with pass/fail criteria before any project file changes
- Splits research, planning, building, and review across the AI CLIs you already have, or runs them in one AI
- Saves progress in a project folder so a new chat or another AI can continue
- Stops at a usage limit and asks you to switch, wait, or cancel
- Checks the result against the criteria you approved

## Who it's for

- **Developers with two or more AI subscriptions:** get a second model to review the work. Try: "Fix the login bug with cli-orchestra. Show me the plan first."
- **Anyone who hits usage limits mid-task:** continue from saved files. Try: "Continue with cli-orchestra."
- **People who want to approve before code changes:** read the plan, then decide. Try: "Add a shipping calculator with cli-orchestra, and stop after the plan."

## About this skill

Runs multi-step coding work as research → plan → build → review across the AI CLIs you already subscribe to, with no extra API billing. It also works with a single AI.

- **What:** four roles share a small folder in your project, `.ai_workspace/`.
- **When:** you want a plan before code, a second model to review the work, or a handoff when a CLI hits its usage limit.
- **Approval:** you see a plan with pass/fail criteria first. In the default mode, no project file changes until you reply `approve`.
- **Not for:** one-line edits, simple questions, or web chats without file access.

Eight Markdown files, no scripts, MIT license.

### First success: the plan appears

Paste this into a new chat in your project folder:

```text
Run this with the cli-orchestra skill. One AI (single-agent), default mode.
Request: pick one function in this project that has no test and add a test for it.
Stop after showing the plan and acceptance criteria. Do not edit project files before I approve.
```

You should see a summary, options with pros and cons, acceptance criteria, and `approve · revise · cancel`. This took 25–26 seconds in two runs on a two-file project with Claude Code 2.1.355.

**Where did you get stuck? One line in a review is enough.**
`Environment:` · `Task given:` · `Stuck at:`

1–2 installs, counted from marketplace downloads · no first-run notes yet; the first one will be posted as written. (2026-12-22)

### Supported CLIs

- **Run through all five stages:** `claude` 2.1.337, `agy` 1.5.25 and 1.5.28 (with the optional Python engine)
- **Run to the plan with skill 0.2.1:** `claude` 2.1.355
- **Options checked only:** `copilot`
- **From official docs, not run:** `codex`, `opencode`, `cursor-agent`
- **Does not run on personal subscriptions:** `gemini` 0.73.0. Use `agy`.

### Where context is stored

Only in `.ai_workspace/` in your project. Delete that folder to erase it. Your code stays, but the run can no longer be resumed.

### Why it needs permissions

1. **What it does:** instructions that keep your AI to research → plan → approval → build → review.
2. **Why:** the terminal runs your AI CLIs and tests; file access writes approved code and `.ai_workspace/`; the network is used by each AI CLI to reach its own provider.
3. **What it does not do:** it sends nothing to the author and does not commit, push, or widen permissions unless you say so. The provider of each AI you assign receives the task and parts of your code.
4. **How to check:** run `git status` to see which files changed, and read the Markdown files yourself.

### About the Snyk warning on skills.sh

1. **Warning:** three medium findings: reading outside web content (W011), an outside dependency (W012), and changing system settings (W013).
2. **Cause:** the December 11 version told the AI to check benchmark web pages, clone and install the optional engine, and write `AGENTS.md`. All three were removed on December 18. skills.sh still shows the December 11 scan.
3. **Other scans of the December 11 version:** Socket Pass, Gen Agent Trust Hub Pass, Agensi passed. Checked on 2026-12-22.
4. **Check it yourself:** open this skill's page on skills.sh and select Snyk.

## When a CLI hits its limit (gallery image: `docs/assets/handoff-demo.png`)

> Your state is saved in `.ai_workspace/`. Reply `switch: claude`, `wait`, or `cancel`. Coming back later? Open the same folder and say "continue with cli-orchestra".
>
> Updates: an agent connected to Agensi always loads the latest approved version. If you installed with npx, run `npx skills update cli-orchestra`.

## Known limitations

> Needs an AI tool that can read and write local files. Using several models needs their CLIs and subscriptions. A switch does not carry over the old conversation, only the saved files. It does not commit or push unless you ask.

## Corrections to the current page

| Now | Change to |
| :--- | :--- |
| Requires Python, Git | No Python. Git recommended |
| Technical details: "Gemini CLI, etc.", "5-stage gated pipeline" | "Claude Code, Antigravity CLI, etc."; the rest can stay |
| Example session assigns Gemini to three roles | Use `agy` (Antigravity); `gemini` refuses personal accounts |
| "Spreads work … to avoid hitting daily usage limits" | "Hands work to another AI you own when one hits its limit" |
| FAQ: continues "without losing context or progress" | "Continues from the saved files. The old conversation does not carry over" |
| "so the AI never forgets the project status" | "so a new chat can read the project status" |
