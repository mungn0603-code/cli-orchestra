# CLI Adapters

Verification tiers used in this file (never assume flags without checking your local version):
- **Live-verified:** Tested end-to-end in the optional Python backend's reference runners
  (`claude_runner.py`, `agy_runner.py`, `base.py`, `nodes.py`).
- **Local `--help`-verified:** Flags confirmed directly against an installed binary's `--help`,
  not yet end-to-end tested in the reference backend.
- **Docs-referenced:** Flags compiled from official CLI documentation; always run `<cli> --help`
  once on the user's machine before the first invocation.

## 0. Startup CLI Discovery (Stage 0 Preflight)

Before proposing a Multi-CLI roster, check which supported CLIs exist on PATH (read-only):

- **macOS / Linux (POSIX shell):**
  ```sh
  for c in claude agy codex gemini copilot opencode cursor-agent agent; do
    command -v "$c" >/dev/null 2>&1 && printf "FOUND: %s -> %s\n" "$c" "$(command -v "$c")"
  done
  ```
- **Windows (PowerShell):**
  ```powershell
  foreach ($c in @('claude','agy','codex','gemini','copilot','opencode','cursor-agent','agent')) {
    $cmd = Get-Command $c -ErrorAction SilentlyContinue
    if ($cmd) { Write-Output "FOUND: $c -> $($cmd.Source)" }
  }
  ```

After the user chooses CLIs, run `<cli> --version` (and `<cli> --help` for any non-live-verified
CLI) once before Stage 1 so flag mismatches fail early rather than mid-build.

## 1. Standard Pluggable Adapter Contract (Bring Your Own CLI)

Any CLI can fill a role slot if it provides all four:

1. **Non-interactive prompt invocation.** One command that takes a prompt, runs to
   completion, and exits without a TUI or approval dialog.
2. **Read-only vs scoped-write mode.** A way to forbid file edits and shell writes for
   research, plan, and review, and a way to allow edits for build.
3. **Output capture.** Structured output (JSON or JSON lines) or plain text you can read from
   stdout. A final answer you can extract is required.
4. **Error classification.** A way to tell rate-limit, auth, and timeout failures apart from
   ordinary failures (exit code, status field, or message text).

If a CLI cannot guarantee requirement 2 for a slot, do not give it that slot. For example, do
not assign a CLI with no read-only mode to `reviewer`.

### Role assignment by number of CLIs

| CLIs | researcher | planner | builder | reviewer | Notes                                        |
|------|------------|---------|---------|----------|----------------------------------------------|
| 1    | A (role-split) | A   | A       | A        | Single-Agent mode. Same boundaries, same artifacts. |
| 2    | A          | B       | B       | A        | Verified reference pairing: A=`agy`, B=`claude`. Reviewer differs from builder. |
| 3    | A          | B       | C       | A or B   | Pick a reviewer that is not C.               |
| 4    | A          | B       | C       | D        | One CLI per slot.                            |

Rule of thumb: the reviewer should not be the builder.

## 2. Verified Adapter #1: Claude Code (`claude`)

Argument list built by `ClaudeCliRunner.build_args`:

| Flag                                  | Purpose                                                                 |
|---------------------------------------|-------------------------------------------------------------------------|
| `-p`                                  | Non-interactive (print) mode                                            |
| `--permission-prompts none`           | No interactive permission prompts; denials are reported in the result   |
| `--output-format stream-json --verbose` | JSON lines. `claude -p` rejects `stream-json` without `--verbose`      |
| `--permission-mode <mode>`            | `plan` (read-only), `acceptEdits` (build after plan approval), `auto` (`turbo` build), `manual` (backend default; `-p` denies its edits)     |
| `--safe-mode`                         | Drops global plugins, hooks, skills, and third-party MCP servers; keeps auth, model choice, and built-in tools |
| `--tools <list>`                      | Drops unused tool schemas. Read-only stages: `Read,Glob,Grep`. Build: `Read,Edit,Write,Glob,Grep,Bash` (`PowerShell` instead of `Bash` on Windows if that is the shell tool) |
| `--allowedTools <tools>`              | Comma-joined allow list. `ClaudeCliRunner.build_args` forwards approved `tool_name` values on permission retries so `Bash` does not re-loop |
| `--disallowedTools <rules>`           | Comma-joined deny rules. Use the git-write block list below on every build |
| `--resume <session_id>`               | Continue an earlier session                                             |
| `--model <name>`                      | Model override                                                          |
| `--json-schema <schema>`              | Constrain the final answer; the reference backend's `review` stage passes it |

Git-write block list for every build (the backend applies it only in `turbo`, as
`TURBO_DISALLOWED_TOOLS` in `nodes.py`):

```text
Bash(git commit:*)  Bash(git push:*)  Bash(git merge:*)  Bash(git -C:*)
PowerShell(git commit:*)  PowerShell(git push:*)  PowerShell(git merge:*)  PowerShell(git -C:*)
```

`git -C <dir>` is blocked because it would slip past the prefix rules. This list is
best-effort. It blocks those specific commands, not every way to change history.

**Slim builder call.** Pre-approve only the shell commands in the approved plan and forbid shell edits
in the handoff:

```sh
claude -p --permission-prompts none --permission-mode acceptEdits --safe-mode \
  --tools Read,Edit,Write,Glob,Grep,Bash --allowedTools "Bash(<exact test command>)" \
  --disallowedTools "Bash(git commit:*)" "Bash(git push:*)" "Bash(git merge:*)" "Bash(git -C:*)" \
  --output-format json < handoff.md
```

Use `acceptEdits` only after plan approval (explicit, or implicit in `auto`/`turbo`). Measured on one small task (add a function and its test,
`sonnet`, 4 runs each, all passing): median input per build call 98K tokens with `--safe-mode` alone,
40K with the tool list, 35K with the tool list and the "edit only with Edit/Write" rule. Denials
fell from 2 of 4 runs to 0 of 4.

**Prompt delivery.** The runner sends the prompt on **stdin**, not as an argument. On Windows
`claude.cmd` runs through `cmd.exe`, where argument prompts break on `& | " %` and hit the
8191-character command-line limit. A variadic `--mcp-config` can also swallow a trailing
positional prompt.

**Permission-approved retries.** After the user approves a denied action, the reference
backend (v0.1.0) re-runs the build and does **both** of these:
- widens the `claude` build mode to `--permission-mode acceptEdits`; and
- forwards the approved `tool_name` values through `--allowedTools <tools>`.

Approval is per tool, not per command: approving `Bash` allows `Bash` as a whole tool, not just
the one command that was denied. `acceptEdits` alone did not stop the repeated `Bash` denials
in live runs; adding `--allowedTools` is what ended the loop. This no-loop behavior is
verified for `claude` only, not for `agy` as a builder. Check `claude --help` only
if a call rejects one of these flags. That is backend behavior: by hand, add only
the approved command, for example `--allowedTools "Bash(<approved command>)"`, never bare `Bash`.

`TURBO_DISALLOWED_TOOLS` is applied only in `turbo` mode in the reference backend. In `default`
mode, after you approve `Bash`, nothing in the backend blocks `git commit` or `git push`, so
the conductor must still enforce the no-git-commit/push rule itself (in the handoff and by
reviewing what the builder ran).

**Notes.**
- The reference backend reuses `session_id` (`--resume`) on same-CLI `plan` and `build` retries,
  and passes `--json-schema` on the `review` stage. Plan output is still requested in the
  prompt and read by extracting the last JSON object from the reply.
- `--model` is supported by the runner and set per stage.
- The result object carries `session_id`, `is_error`, `permission_denials`, and an optional
  `api_error_status` (HTTP-like status code).

## 3. Verified Adapter #2: Antigravity CLI (`agy`)

Argument list built by `AgyCliRunner.build_args`:

| Flag                          | Purpose                                                                  |
|-------------------------------|--------------------------------------------------------------------------|
| `-p <prompt>`                 | Non-interactive; the prompt is the flag's value (passed as an argument)  |
| `--output-format stream-json` | JSON lines; the final object has `status`, `response`, `conversation_id` |
| `--mode plan\|accept-edits\|auto` | Plan = read-only. Omitted for the default build mode                 |
| `--json-schema <schema>`      | Constrain the final answer to a schema                                   |
| `--print-timeout <N>s`        | The runner sets 90% of its own timeout so `agy` can emit a structured error before being killed |
| `--conversation <id>`         | Continue an earlier conversation                                         |
| `--model <name>`              | Model override                                                           |

**Windows caveat.** Prefer a native `agy.exe` over a `.cmd` wrapper. The runner resolves
`.exe`, then `.cmd`, then `.bat`. Because `agy` takes its prompt as an argument (stdin
delivery is unverified), a `.cmd` wrapper puts the prompt through `cmd.exe` quoting, which is
fragile for prompts containing `& | " %` or very long text.

**Live-verified pitfall.** In `--mode plan`, if the model tries to run a shell command such as
`pytest`, the action is recorded under `denied_actions` and the result can come back with an
**empty `response` and `status: "SUCCESS"`**. A passing status does not mean you got an
answer. For `agy` review and research prompts:
- state explicitly that shell commands are forbidden and the answer must come from reading files;
- pass `--json-schema` so an empty answer fails validation instead of passing silently;
- treat an empty `response` as a failed stage and retry or report it. Never read it as "passed".

The reference backend (v0.1.0) applies these guards: `AgyCliRunner` parses `denied_actions` into
`permission_denials`, and the `review` node passes `--json-schema` and explicitly forbids shell
commands in the read-only review prompt. When you orchestrate by hand, apply the same guards
yourself.

## 4. Error Classification & Safe Fallback Checklist

Classification used by the reference `classify_error` (case-insensitive substring match on
the CLI's message and stderr; phrases only, so a model quoting the word "quota" does not
trigger it):

| Kind         | Triggers                                                                                         |
|--------------|--------------------------------------------------------------------------------------------------|
| `rate_limit` | HTTP status 429, or text: `rate limit`, `rate_limit`, `usage limit`, `quota exceeded`, `too many requests`, `hit your limit`, `resource_exhausted` |
| `auth`       | HTTP status 401 or 403, or text: `unauthorized`, `not logged in`, `please log in`, `authentication failed`, `authentication_error`, `invalid api key` |
| `timeout`    | The runner's outer time limit fired (exit code 124)                                              |
| `unknown`    | Any other non-zero exit or unparseable output                                                    |

Only `rate_limit`, `auth`, and `timeout` are fallback candidates. `unknown` stops the run for
the user to look at. In the reference code only `claude` reports an HTTP status; for `agy`
the text phrases decide.

Fallback checklist:
- [ ] Save state to `.ai_workspace/` (`status.md`, pending handoff).
- [ ] Tell the user which CLI failed, at which stage, and why.
- [ ] Ask before switching. Do not switch silently.
- [ ] Choose the replacement CLI. The reference backend only knows the `claude` <-> `agy`
      pair; with other CLIs you pick the replacement yourself.
- [ ] **Clear the failed CLI's `--model` and `session_id`.** Model names and session IDs are
      CLI-specific. (The reference backend's `fallback_gate` clears both `role_models[stage]` and
      `stage_sessions[stage]`; when you orchestrate by hand, do the same.)
- [ ] Re-run the stage from its handoff. The working tree is kept; the conversation is not.
- [ ] Count the switch. At most **2** per task, then stop and report.
