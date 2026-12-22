# Quick Run Card

Everything a normal `claude` / `agy` run needs. Open another reference only when this card or
`SKILL.md` section 8 says so. At a Plan Gate, use the decision card in `output-schemas.md`.
These flags are verified: do not run `--help` for `claude` or `agy`.

## Calls

Write the handoff to a file first. **Never paste handoff text into a double-quoted shell argument:** the
shell would run any backticks or `$()` in it.

```sh
# claude, read-only (research, plan, review)
claude -p --permission-prompts none --permission-mode plan --safe-mode --tools Read,Glob,Grep \
  --model <model> --output-format json < .ai_workspace/t1-h1.md

# claude, build (after plan approval only)
claude -p --permission-prompts none --permission-mode acceptEdits --safe-mode \
  --tools Read,Edit,Write,Glob,Grep,Bash --allowedTools "Bash(<exact test command>)" \
  --disallowedTools "Bash(git commit:*)" "Bash(git push:*)" "Bash(git merge:*)" "Bash(git -C:*)" \
  --model <model> --output-format json < .ai_workspace/t1-h3.md

# agy, read-only
test -s .ai_workspace/t1-h4.md && agy -p "$(cat .ai_workspace/t1-h4.md)" --mode plan --output-format json --print-timeout 300s
```

PowerShell has no `<` redirection. Use this instead (keeps non-English text intact):

```powershell
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()
Get-Content -Raw -Encoding UTF8 .ai_workspace/t1-h1.md | claude -p <same flags>
agy -p "Read .ai_workspace/t1-h4.md and do exactly what it says." --mode plan <same flags>
```

If the build's shell tool is `PowerShell`, write `PowerShell` instead of `Bash` in `--tools`,
`--allowedTools`, and `--disallowedTools`.

`agy` as builder, resume flags, or any failure: `cli-adapters.md`.

- An empty answer or a non-empty denial list is a failed call, even with exit code 0. For a read-only
  role, retry once with "no shell commands" added, then stop and report. It is never a pass, does not
  count as a failed review, and does not go to the builder. For a build, pause and ask.
- Tell read-only roles: "Judge by reading files only. Do not run shell commands."
- Prefer full model IDs. A short alias such as `haiku` can resolve to another model.
- If the returned model is not the one requested, record it and go on. Re-run only if it makes the
  reviewer the same model as the builder.

## Handoff (h1 research, h2 plan, h3 build, h4 review)

Use a new file name for every task and retry (`t1-h3.md`, `t1-h3b.md`), so a failed write can never send
an old handoff.

```markdown
## 1. Role and goal (the user's request, unchanged)
## 2. Decisions, acceptance criteria, and previous result (result at most 1,500 characters)
## 3. Files, allowed shell commands, and constraints (explicit list, no commit or push)
## 4. Output format
```

- Plan output: one JSON object with `summary`, `why`, `alternatives[{name,pros,cons}]`,
  `acceptance_criteria[]`, `commands[]`, `adr{title,context,decision,rejected_alternatives}`.
- Review output: one JSON object `{"passed": true|false, "issues": ["BLOCKER: criterion, reason, file:line",
  "NOTE: ..."]}`. Put this in the review handoff: "`BLOCKER` = a criterion fails, or the change adds a
  correctness, security, data-loss, or regression defect, even if no criterion covers it. When unsure,
  use `BLOCKER`. `passed` is false if there is any `BLOCKER`." Report every `NOTE` to the user.

## Hub files

| File | Write it | Content |
|---|---|---|
| `status.md` | init, every stage change | skill digest, mode, roster, tier, stage, failed reviews, CLI switches |
| `board.md` | after plan, finalize | task table: id, owned files, state |
| `progress.md` | after every stage | append: date, stage, decision, snapshot hash |
| `acceptance_criteria.md` | after plan | numbered criteria and the test command |
| `adr/NNNN-<slug>.md` | after plan | Status, Date, Context, Decision, Rejected Alternatives |
| `context_summary.md` | finalize | `Source: <git HEAD or non-git>`, then at most 800 characters for the next session |
| `metrics.csv` | after every delegated call | one row per call, header below |

```csv
time,stage,cli,model,input,cache_write,cache_read,output,seconds,turns,denials,handoff_chars,issues_found,issues_real,ok
```

Real input = `input + cache_write + cache_read`. `thinking_tokens` is already inside `output`.
Unknown values are `N/A`.

## Fewer Conductor turns

The Conductor re-sends its whole context every turn and is usually the largest cost of a run.

- In one message, record the last result, write the next handoff, then start the next stage call. Stop at
  every gate: never start a stage in the message that asks for approval or before it is given.
- Create hub files with the Write tool. Shell heredocs, loops, and `$variables` are often denied and
  cost a turn.
- After build, run the test command, `git status --short`, and `git diff` together.
- Keep long output off the screen. If an answer, report, table, or log is over about 3,000 characters,
  save it to `.ai_workspace/raw/` and show only the verdict, changed files, and key numbers. This never
  shortens a gate card or the final report: always show the criteria, commands to approve, every `BLOCKER`
  and `NOTE`, denials, tests not run, and open issues.
- Resume a CLI session only to retry the same task. Start a new one for a review or for new files.
- Do not re-read files you just wrote, and do not open files only to paste them into a handoff:
  give the role their paths.
- If the existing hub has only `status.md` or is empty, do not read the rest.
