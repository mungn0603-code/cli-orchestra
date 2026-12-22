# Other CLI Adapters

Open this only when a CLI other than `claude` or `agy` is assigned to a slot. The adapter contract
and error handling in `cli-adapters.md` still apply.

> Run `<cli> --help` once on the user's machine before the first call in a session to confirm
> flags for the installed version.

### A. GitHub Copilot CLI (`copilot`) — Local `--help`-verified

| Capability | Verified flags |
|------------|----------------|
| Non-interactive | `copilot -p "<prompt>" --no-ask-user` |
| Output capture | `--output-format json` (JSONL, one JSON object per line) or `-s` / `--silent` (plain text without stats) |
| Read-only (`research`, `plan`, `review`) | `--mode plan --no-ask-user --disable-builtin-mcps` (optionally narrow with `--available-tools=...` or `--deny-tool=...`) |
| Scoped-write (`build`) | Requires explicit tool permission in non-interactive mode: `--allow-tool=...` (preferred) or `--allow-all-tools` paired with `--deny-tool` for git write commands |
| Resume / session | `-r <id>` / `--resume=<id>` or `--session-id <id>` |
| Model / reasoning / context | `--model <name>`, `--effort <none|low|medium|high|xhigh|max>`, `--context <default|long_context>` |

Example read-only invocation:
```sh
copilot -p "<handoff>" --mode plan --no-ask-user --disable-builtin-mcps --output-format json
```

### B. OpenAI Codex CLI (`codex`) — Docs-referenced

| Capability | Documented flags (confirm with `codex exec --help`) |
|------------|-----------------------------------------------------|
| Non-interactive | `codex exec "<prompt>"` (progress on stderr, final answer on stdout) |
| Read-only (`research`, `plan`, `review`) | `--sandbox read-only` (or `-s read-only`) and `-a never` / `--ask-for-approval never` |
| Scoped-write (`build`) | `--sandbox workspace-write` (or `-s workspace-write`) |
| Output capture | `--json` (JSONL stream with `thread_id`), `-o <path>` (write final message to file), `--output-schema <schema.json>` |
| Model / resume | `--model <name>` (confirm flag via `--help`); top-level session continuation uses `codex resume --last` (non-interactive `codex exec` normally runs fresh from a handoff) |

Example read-only invocation:
```sh
codex exec --sandbox read-only -a never --json "<handoff>"
```

### C. Google Gemini CLI (`gemini`) — Docs-referenced

| Capability | Documented flags (confirm with `gemini --help`) |
|------------|-------------------------------------------------|
| Non-interactive | `gemini -p "<prompt>"` or pipe via stdin (`... | gemini --output-format json`) |
| Read-only (`research`, `plan`, `review`) | `--approval-mode plan` |
| Scoped-write (`build`) | `--approval-mode auto_edit` (auto-approves file edits) or `--approval-mode default` |
| Output capture | `--output-format json` (`{"response", "stats", "error"}`) or `--output-format stream-json` (JSONL) |
| Resume / model | `--resume <uuid|index|latest>` (or `-r`), `--model <name>` |

Example read-only invocation:
```sh
gemini -p "<handoff>" --approval-mode plan --output-format json
```

### D. OpenCode CLI (`opencode`) — Docs-referenced

| Capability | Documented flags (confirm with `opencode run --help`) |
|------------|-------------------------------------------------------|
| Non-interactive | `opencode run "<prompt>"` (supports stdin piping) |
| Read-only (`research`, `plan`, `review`) | `--agent plan` (or configure `"edit": "deny"`, `"bash": "deny"` in `opencode.json`) |
| Scoped-write (`build`) | Default build agent (confirm non-interactive permission handling via `--help`) |
| Output capture | `--format json` (JSON event stream) |
| Resume / model | `--session <id>` / `-c`, `--model <provider/model>` |

Example read-only invocation:
```sh
opencode run --agent plan --format json "<handoff>"
```

### E. Cursor Agent CLI (`cursor-agent` / `agent`) — Docs-referenced

| Capability | Documented flags (confirm with `cursor-agent --help`) |
|------------|-------------------------------------------------------|
| Non-interactive | `cursor-agent -p "<prompt>"` (or `agent --print`) |
| Read-only (`research`, `plan`, `review`) | `--mode=ask` (read-only Q&A/exploration) or `--mode=plan` (read-only planning) |
| Scoped-write (`build`) | Omit read-only mode (confirm write-permission flags via `--help`) |
| Output capture | `--output-format json` or `--output-format stream-json` |

Example read-only invocation:
```sh
cursor-agent -p --mode=plan --output-format json "<handoff>"
```

### F. Custom / In-House CLI Template (Bring Your Own CLI)

For any other CLI, run `<cli> --help` and fill in this block before assigning it to a slot. The
workflow does not change; only this adapter block does.

```text
Adapter: <name>
Read-only invocation:   <command that cannot write files or run write-capable shell>
Scoped-write invocation: <command allowed to edit files in the project directory>
Prompt delivery:        <stdin | argument | file>
Output capture:         <JSON lines | single JSON | plain text, and where the final answer is>
Resume/continue flag:   <flag, or "none">
Rate-limit signals:     <message text or exit code>
Auth signals:           <message text or exit code>
Timeout:                <flag, or wrap with your shell's timeout>
```

If you cannot confirm a read-only mode, assign the CLI to `builder` only, or do not use it.
