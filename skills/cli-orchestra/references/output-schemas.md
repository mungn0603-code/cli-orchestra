# Output Schemas and Templates

The plan and review shapes below mirror `_PLAN_JSON` and `_REVIEW_JSON` in the reference
backend's `nodes.py`. That code writes its prompts in Korean; field names are identical and the
wording here is translated. The ADR and troubleshooting templates use English headings, which
the backend's `store.py` can still read (see notes under each).

## Plan JSON

Ask the planner to end its answer with exactly one JSON object. The reference parser takes
the **last** JSON object found in the output.

```json
{
  "summary": "One or two sentences a non-developer can understand",
  "why": "Why this approach",
  "alternatives": [
    {"name": "...", "pros": "...", "cons": "..."}
  ],
  "acceptance_criteria": ["Verifiable pass/fail check", "..."],
  "adr": {
    "title": "...",
    "context": "...",
    "decision": "...",
    "rejected_alternatives": "..."
  }
}
```

Concrete example:

```json
{
  "summary": "Add a login rate limiter so repeated failed attempts are temporarily blocked.",
  "why": "Credential-stuffing attempts are currently unbounded; a small in-process limiter fixes this without new infrastructure.",
  "alternatives": [
    {"name": "In-process counter", "pros": "No new dependency; simple", "cons": "Resets on restart; not shared across instances"},
    {"name": "Redis-backed limiter", "pros": "Shared and persistent", "cons": "New service to run and secure"}
  ],
  "acceptance_criteria": [
    "The 6th failed login within 10 minutes for one account returns HTTP 429",
    "A successful login resets the counter for that account",
    "tests/auth/test_rate_limit.py covers both cases and passes"
  ],
  "adr": {
    "title": "Use an in-process login rate limiter",
    "context": "Failed logins are unbounded and the service runs as a single instance.",
    "decision": "Track failures per account in memory with a 10-minute window.",
    "rejected_alternatives": "Redis-backed limiter: extra infrastructure not justified at this scale."
  }
}
```

Missing fields are tolerated by the reference parser (they become empty), but an empty
`acceptance_criteria` leaves the reviewer nothing to check. Do not approve a plan without them.

## Review JSON

Ask the reviewer to end its answer with exactly one JSON object:

```json
{"passed": true | false, "issues": ["Unmet criterion and why", "..."]}
```

Examples:

```json
{"passed": true, "issues": []}
```

```json
{"passed": false, "issues": [
  "Criterion 2 unmet: the counter is not reset after a successful login (src/auth/limiter.py:41).",
  "Criterion 3 unmet: tests/auth/test_rate_limit.py has no case for the reset."
]}
```

Interpretation rules (as in the reference backend): `passed` counts only if it is exactly
`true`. Unparseable output is a failed review. If a failed review has no issues listed, record
"review result could not be parsed" as the issue so the builder still gets feedback.
Each issue should name the criterion and give evidence.

## ADR Markdown Template

File: `.ai_workspace/adr/NNNN-<slug>.md` (4-digit number, one higher than the largest existing
number; lowercase hyphenated slug).

```markdown
# ADR-NNNN: <Title>

- **Status:** Accepted
- **Date:** YYYY-MM-DD

## Context
<Why this decision was needed>

## Decision
<What was decided>

## Rejected Alternatives
<What was considered and why it lost>
```

Compatibility note: the backend's `list_adrs` reads the file name and the first `#` heading,
so this template and its numbering work with it. The backend itself writes the same structure
with Korean section titles; the section titles are not parsed.

## Troubleshooting Note Markdown Template

File: `memory_vault/troubleshooting/YYYYMMDD-<slug>.md`. Record one only when a real pitfall
was solved and is likely to recur.

```markdown
# <Short descriptive title>

## Symptom
<What was observed: error text, wrong behavior>

## Root Cause
<Why it happened>

## Fix
<What resolved it>

## Prevention
<A check or habit that avoids it next time>
```

Compatibility note: the backend's `reindex_troubleshooting` assigns text to a field by
looking for the keywords `symptom`, `root cause`, `fix`, and `prevention` (case-insensitive)
in each `##` heading, and uses the first `# ` line as the title. Keep those four words, in
English, in the four headings and notes stay re-indexable if the optional MCP server is
enabled later. Do not put a second keyword in a heading (for example "Fix and Prevention"),
because only the first match is used.

## User-Facing Gate & Final Report Templates

Use these structured templates whenever communicating with the user so choices are effortless
to compare and outcomes are backed by real numbers.

### Plan Gate Decision Card

```markdown
### Plan Approval Needed
- **Summary:** <1-2 plain sentences>
- **Why this approach:** <1-2 sentences>

| Option | Pros | Cons |
| :--- | :--- | :--- |
| **<Option A> (Recommended)** | <key benefit> | <trade-off> |
| <Option B> | <key benefit> | <trade-off> |

**Acceptance criteria (pass/fail):**
1. <verifiable check 1>
2. <verifiable check 2>

**Reply with one choice:** `approve` (start build) · `revise: <feedback>` · `cancel`
```

### Final Quantitative Report

```markdown
### Run Summary: <Completed | Accepted with issues | Rolled back | Aborted>
- **Outcome:** <1-line result and review verdict>
- **Changed files:** <file list, or "none">

| Metric | Observed Value |
| :--- | :--- |
| Active mode & roles | <e.g., default · agy(research/review) + claude(plan/build)> |
| Human pauses | <count> |
| Review loops | <count> (verdict: <passed/failed>) |
| Troubleshooting notes matched | <count> |
| Handoff compaction | <raw chars -> compacted chars, or N/A> |
| Delegated CLI time / tokens | <sum from CLI JSON output, or N/A in single-agent mode> |

- **Caveats / unresolved:** <items, or "none">
- **Next step:** Reply `commit` to stage/commit, or tell me what to adjust next.
```

Reporting rule: never estimate or invent token counts or durations. Report only values directly
observed or returned by delegated CLI output; write `N/A` if a metric was not produced.
