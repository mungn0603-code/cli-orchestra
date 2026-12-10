from __future__ import annotations

from typing import Any, Literal, TypedDict

ApprovalMode = Literal["gate", "auto"]

DEFAULT_ROLE_ASSIGNMENTS: dict[str, str] = {
    "research": "agy",
    "plan": "claude",
    "build": "claude",
    "review": "agy",
}


class OrchestraState(TypedDict, total=False):
    """Checkpointed graph state: only str/int/bool/list/dict values (no Pydantic objects).

    Live RunnerEvents are NOT stored here; they go out through the custom stream channel.
    """

    # Identity
    thread_id: str
    project_dir: str
    user_request: str

    # Policy
    approval_mode: str  # ApprovalMode
    max_review_loops: int
    max_fallback_switches: int
    role_assignments: dict[str, str]  # stage -> "claude" | "agy"

    # Stage outputs
    troubleshooting_notes: list[str]
    research_brief: str
    plan_doc: dict[str, Any]  # summary, why, alternatives, acceptance_criteria, adr
    plan_feedback: str
    plan_approved: bool
    acceptance_criteria: list[str]
    adr_file: str
    git_snapshot: dict[str, str]  # head, stash ({} for non-git folders)
    build_permission_mode: str  # PermissionMode value for the next build call
    build_summary: str
    permission_denials: list[dict[str, Any]]
    approved_permissions: list[dict[str, Any]]
    review_result: dict[str, Any]  # passed, issues
    review_loops: int

    # Errors / fallback
    last_error: dict[str, str]  # stage, cli, error_kind, message ({} = none)
    fallback_switches: int

    # Compaction / metrics / outcome
    handoff_summary: str
    metrics: dict[str, int]
    status: str  # running | completed | accepted_with_issues | rolled_back | aborted | failed
    final_summary: str


def initial_state(
    *,
    thread_id: str,
    project_dir: str,
    user_request: str,
    approval_mode: ApprovalMode = "gate",
    max_review_loops: int = 3,
    max_fallback_switches: int = 2,
    role_assignments: dict[str, str] | None = None,
) -> OrchestraState:
    if approval_mode not in ("gate", "auto"):
        raise ValueError(f"approval_mode must be 'gate' or 'auto', got {approval_mode!r}")
    return OrchestraState(
        thread_id=thread_id,
        project_dir=project_dir,
        user_request=user_request,
        approval_mode=approval_mode,
        max_review_loops=max_review_loops,
        max_fallback_switches=max_fallback_switches,
        role_assignments={**DEFAULT_ROLE_ASSIGNMENTS, **(role_assignments or {})},
        review_loops=0,
        fallback_switches=0,
        last_error={},
        status="running",
    )
