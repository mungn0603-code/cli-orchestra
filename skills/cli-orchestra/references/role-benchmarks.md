# Universal Role-to-Benchmark Model Selection Guide

Do not hardcode one fixed CLI pair or rely on a single overall leaderboard rank. Use this guide
during **Stage 0 Preflight** to build a tailored 4-slot recommendation for **any** set of CLIs
and models the user has installed or selects—whether 1 multi-model CLI, 2 CLIs, 3+ CLIs, or a
newly released/custom model.

## 1. Benchmark Dimensions by Role

| Slot | Primary capability needed | Benchmark dimensions to check | What to watch out for |
|------|---------------------------|---------------------------------|-----------------------|
| `researcher` (read-only) | Reading large codebases accurately without missing cross-file links or inventing facts | **Long-context retrieval & repo comprehension:** MRCR (multi-round recall across 128K-1M+ tokens), LongCodeBench / LongCodeU, RepoQA. **Factuality:** grounded citation accuracy / low hallucination. | Short-function scores (like HumanEval) do not measure multi-file retention. Avoid models that degrade steeply on large repos. |
| `planner` (read-only) | Root-cause analysis, trade-off evaluation ("why"-first), edge-case anticipation, verifiable criteria | **Deep multi-step reasoning:** GPQA Diamond (proxy for deep reasoning), high-effort reasoning suites. **Repo-level problem formulation:** SWE-bench Pro / Verified. **Structured instruction following:** strict JSON/schema adherence. | Lightweight fast models often miss edge cases or write vague acceptance criteria. Higher reasoning effort once in `plan` prevents expensive `build`/`review` loops. |
| `builder` (scoped write) | Applying clean multi-file edits, running tests/tools, debugging iteratively until criteria pass | **End-to-end repo issue resolution:** SWE-bench Pro / SWE-bench Verified / SWE-bench Multilingual. **Terminal & tool execution:** Terminal-Bench. **Multi-language editing precision:** Aider Polyglot, LiveCodeBench. | Pure reasoning models that struggle with diff formatting or tool calls waste turns on patch failures. Favor proven agentic coding + terminal execution. |
| `reviewer` (read-only) | Catching subtle logic bugs, untested branches, maintainability flaws, and unmet criteria | **PR code review & defect detection:** ReviewBench / ReviewBench-M (grounded precision/recall on real PRs). **Security & regression auditing:** security benchmarks (e.g., CyberSecEval). **Cross-family independence:** must differ from `builder`. | ReviewBench shows over half of test-passing patches still fail maintainability or edge-case checks. A model reviewing its own patch tends to approve it. |

## 2. Universal Role Recommendation Algorithm (Works for Any AI Mix)

Run these 4 steps on **whatever CLIs and models** were detected or named by the user:

### Step A — Build the Candidate Pool (`CLI x Model`)
List every available `(cli, model, family, read_only_ok)` candidate:
- **Multi-model CLIs count as multiple candidates:** CLIs such as `copilot`, `opencode`,
  `cursor-agent`, `agy`, or `claude` can expose different model families or tiers via `--model`.
  Even a single multi-model CLI can achieve cross-family review by pairing two model families.
- **Enforce read-only eligibility:** Any CLI that cannot enforce read-only mode is marked
  `read_only_ok = false` (eligible for `builder` only).
- **Rate each candidate on 4 axes (`R` Context/Reading, `P` Deep Reasoning, `B` Agentic Coding,
  `V` Critical Review):** Use the benchmark dimensions in Section 1. If a newly released or custom
  model's standings are unknown, do not fetch external web pages—ask the user which model they
  trust most for deep reasoning vs fast coding (or rely on the Section 1 criteria) before guessing.

### Step B — Assign Slots in Strict Priority Order
1. **`builder` first:** Pick the candidate with the strongest **Agentic Coding (`B`)** score and
   reliable scoped-write / tool-use support.
2. **`reviewer` second (Cross-Family Rule):** Exclude candidates from the **same model family** as
   `builder` whenever another family exists. From the remaining `read_only_ok` candidates, pick
   the highest **Critical Review (`V`) + Deep Reasoning (`P`)** score.
   - *Fallback (only 1 model family available):* Pick a **higher reasoning tier** (or a clean
     fresh session) than `builder` and tell the user cross-family review was not possible.
3. **`planner` third:** From `read_only_ok` candidates, pick the highest **Deep Reasoning (`P`)**
   candidate (preferring higher reasoning effort on complex tasks). Sharing a CLI with `builder`
   or `reviewer` is fine because `plan` is read-only and outputs locked acceptance criteria.
4. **`researcher` fourth:** From `read_only_ok` candidates, pick the highest **Context & Reading
   (`R`)** candidate, favoring wide reliable context and fast/low-cost throughput so codebase
   exploration does not exhaust the `planner`/`builder` subscription quota.

### Step C — Balance Quotas & Avoid Redundant Self-Calls
- **Spread subscription load:** When 2+ CLIs have similar scores for a slot, prefer the CLI with
  fewer assigned slots so 5-hour/daily subscription limits stretch further.
- **Conductor in-session rule:** If the host agent (Conductor) itself already matches a slot's
  assigned CLI/model, run that slot directly in-session rather than spawning a redundant nested
  shell process—unless the user explicitly wants an isolated fresh context.

### Step D — Present the Recommendation Card (Stage 0 Setup Gate)
Always show a 4-row table with a 1-line benchmark reason for every slot, plus one-line reply
options so the user can accept or override in a single turn:

```markdown
Detected CLIs: <list> (Conductor: <host>)

| Slot | Recommended CLI / Model | Why (Benchmark Basis) |
|------|-------------------------|-----------------------|
| `researcher` | <cli / model> | Wide context & repo recall (MRCR / LongCodeBench) |
| `planner`    | <cli / model> | Strongest deep reasoning (GPQA Diamond / SWE-bench) |
| `builder`    | <cli / model> | Top agentic editing & terminal execution (SWE-bench / Terminal-Bench) |
| `reviewer`   | <cli / model> | Cross-family defect detection (ReviewBench; different family from builder) |

Reply `go` to run with `default` autonomy, or override any slot / tier (`request_review`, `default`, `auto`, `turbo`) / `single` mode.
```

## 3. Reference Pairing Examples (Illustrations of Step B)

These are examples of what the algorithm produces—never limit the user to these combinations:

| User's available AIs | Typical recommended split | Why |
|----------------------|---------------------------|-----|
| **`claude` + `agy`** *(live-verified pair)* | `researcher`: `agy`, `planner`: `claude`, `builder`: `claude`, `reviewer`: `agy` | Cross-family review (`agy` vs `claude`); wide-context reader on `researcher`; proven reference pairing. |
| **`claude` + `codex`** | `researcher`: faster/wider-context CLI, `planner`: highest-reasoning tier, `builder`: strongest agentic coder, `reviewer`: **other** CLI from `builder` | Cross-family review between Anthropic and OpenAI models; balanced quota across both subscriptions. |
| **`claude` + `gemini`** or **`codex` + `gemini`** | `researcher`: `gemini`, `planner`: top reasoner, `builder`: `claude` or `codex`, `reviewer`: `gemini` (or vice versa if `gemini` builds) | Uses Gemini's large context window for `researcher` while keeping `reviewer` on a different family from `builder`. |
| **3+ CLIs (e.g., `claude` + `agy` + `copilot`, or `claude` + `codex` + `gemini`)** | Spread across all 3: widest context on `researcher`, deepest reasoner on `planner`, top agentic coder on `builder`, independent family on `reviewer` | Maximizes specialization and stretches rate limits across 3 separate subscriptions. |
| **1 multi-model CLI (`copilot` / `opencode` / `cursor-agent`)** | Use `--model` to pair **two different model families** (e.g., Model Family A for `researcher`/`reviewer`, Model Family B for `planner`/`builder`) | Achieves cross-family review without needing a second CLI binary. |
| **1 CLI, 1 model family (or Single-Agent mode)** | High-reasoning tier for `planner` & `reviewer`; fast coding tier for `researcher` & `builder` | Preserves read/write boundaries and puts reasoning budget where it matters most; disclose single-family limitation. |
| **Any other / newly released AI (e.g., DeepSeek, Qwen, custom CLI)** | Apply Step A-C using its read-only support, context length, reasoning strength, and coding reliability; ask the user if benchmark standings are unknown | Keeps the workflow evergreen as new CLIs and models appear. |
