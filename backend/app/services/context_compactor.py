from __future__ import annotations

METRIC_KEYS = (
    "duration_ms",
    "total_tokens",
    "human_interventions",
    "troubleshooting_hits",
    "raw_chars",  # text a handoff would carry without compaction
    "compacted_chars",  # length of the handoff notes actually passed on
)


def empty_metrics() -> dict[str, int]:
    return dict.fromkeys(METRIC_KEYS, 0)


def add_metrics(metrics: dict[str, int] | None, **deltas: int) -> dict[str, int]:
    """Return a new metrics dict with `deltas` added (never mutates checkpointed state)."""
    unknown = set(deltas) - set(METRIC_KEYS)
    if unknown:
        raise ValueError(f"unknown metric(s): {sorted(unknown)}")
    merged = {**empty_metrics(), **(metrics or {})}
    for key, value in deltas.items():
        merged[key] += int(value)
    return merged


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}\n…(이하 {len(text) - limit}자 생략)"


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "- (아직 없음)"


def build_handoff(
    *,
    goal: str,
    decisions: list[str],
    acceptance_criteria: list[str],
    previous_stage: str,
    previous_result: str,
    next_instruction: str,
    max_result_chars: int = 1500,
) -> str:
    """4-part handoff note passed to the next stage instead of the raw transcript."""
    return "\n".join(
        [
            "## ① 핵심 목표 (변하지 않음)",
            goal.strip(),
            "",
            "## ② 확정된 설계 결정 · 합격 기준",
            _bullets(decisions),
            "",
            "합격 기준:",
            _bullets(acceptance_criteria),
            "",
            f"## ③ 직전 단계 결과 ({previous_stage})",
            _clip(previous_result, max_result_chars) or "(결과 없음)",
            "",
            "## ④ 다음 단계 지시",
            next_instruction.strip(),
        ]
    )
