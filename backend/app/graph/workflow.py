from __future__ import annotations

import asyncio
import os
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from backend.app.graph.nodes import (
    OrchestraNodes,
    RunnerFactory,
    after_build,
    after_plan,
    after_research,
    after_review,
    start_route,
)
from backend.app.graph.state import OrchestraState
from mcp_server.store import MemoryStore


def build_workflow(
    runner_factory: RunnerFactory,
    memory_store: MemoryStore,
    checkpointer: BaseCheckpointSaver,
) -> CompiledStateGraph:
    """research -> plan -> plan_gate -> build -> review -> finalize, with gate side exits.

    skip_research starts at plan. approval_mode "request_review" adds research_gate,
    build_gate and final_gate; "auto"/"turbo" pass plan_gate without pausing.
    Gate nodes route themselves with Command(goto=...); execution nodes use conditional edges.
    """
    nodes = OrchestraNodes(runner_factory, memory_store)
    graph = StateGraph(OrchestraState)
    for name in (
        "research",
        "research_gate",
        "plan",
        "plan_gate",
        "build",
        "build_gate",
        "permission_gate",
        "review",
        "review_limit_gate",
        "final_gate",
        "fallback_gate",
        "finalize",
    ):
        graph.add_node(name, getattr(nodes, name))
    graph.add_conditional_edges(START, start_route)
    graph.add_conditional_edges("research", after_research)
    graph.add_conditional_edges("plan", after_plan)
    graph.add_conditional_edges("build", after_build)
    graph.add_conditional_edges("review", after_review)
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


class ProjectLockRegistry:
    """One asyncio.Lock per project folder so two runs never edit the same tree at once.

    Hold the lock around each ainvoke/astream call (start and every resume) of that project.
    """

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    def get(self, project_dir: str | Path) -> asyncio.Lock:
        key = os.path.normcase(str(Path(project_dir).resolve()))
        return self._locks.setdefault(key, asyncio.Lock())
