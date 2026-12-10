from __future__ import annotations

from typing import Any, Literal, TypedDict, get_args

# request_review: pause after every stage | default: pause at plan approval only
# auto: no plan pause | turbo: auto + claude builds in auto permission mode (git writes blocked)
ApprovalMode = Literal["request_review", "default", "auto", "turbo"]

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
    role_models: dict[str, str]  # stage -> model name passed to the CLI (absent = CLI default)
    # stage -> CLI session id, kept only for plan/build so same-CLI retries reuse prompt cache
    stage_sessions: dict[str, str]
    prior_context: str  # summary of the previous run for follow-up requests ("" = none)
    skip_research: bool  # start at plan (follow-ups)

    # Stage outputs
    troubleshooting_notes: list[str]
    research_brief: str
    plan_doc: dict[str, Any]  # summary, why, alternatives, acceptance_criteria, adr
    plan_feedback: str
    plan_approved: bool
    acceptance_criteria: list[str]
    adr_file: str
    git_snapshot: dict[str, Any]  # head, stash, untracked ({} for non-git folders)
    head_after: str  # HEAD after the last build ("" for non-git folders)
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
    # running | paused | interrupted | completed | accepted_with_issues | rolled_back
    # | aborted | failed
    status: str
    final_summary: str


def initial_state(
    *,
    thread_id: str,
    project_dir: str,
    user_request: str,
    approval_mode: ApprovalMode = "default",
    max_review_loops: int = 3,
    max_fallback_switches: int = 2,
    role_assignments: dict[str, str] | None = None,
    role_models: dict[str, str] | None = None,
    prior_context: str = "",
    skip_research: bool = False,
) -> OrchestraState:
    if approval_mode not in get_args(ApprovalMode):
        raise ValueError(
            f"approval_mode must be one of {get_args(ApprovalMode)}, got {approval_mode!r}"
        )
    return OrchestraState(
        thread_id=thread_id,
        project_dir=project_dir,
        user_request=user_request,
        approval_mode=approval_mode,
        max_review_loops=max_review_loops,
        max_fallback_switches=max_fallback_switches,
        role_assignments={**DEFAULT_ROLE_ASSIGNMENTS, **(role_assignments or {})},
        role_models=dict(role_models or {}),
        stage_sessions={},
        prior_context=prior_context,
        skip_research=skip_research,
        review_loops=0,
        fallback_switches=0,
        last_error={},
        status="running",
    )
