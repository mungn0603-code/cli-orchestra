"""Run presets stored in <vault>/presets.json, plus the input validators the API reuses."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, get_args

from backend.app.graph.state import DEFAULT_ROLE_ASSIGNMENTS, ApprovalMode

APPROVAL_MODES: tuple[str, ...] = get_args(ApprovalMode)
CLI_NAMES = ("claude", "agy")
STAGES = tuple(DEFAULT_ROLE_ASSIGNMENTS)
# C8: model names end up in CLI argv; allow only plain model identifiers.
MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._:\-\[\]/]+$")
PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_REVIEW_LOOPS_RANGE = (1, 10)

DEFAULT_PRESETS: list[dict[str, Any]] = [
    {
        "id": "quick-fix",
        "name": "빠른 수정",
        "role_assignments": {},
        "role_models": {"plan": "sonnet", "build": "sonnet"},
        "approval_mode": "auto",
        "fake": False,
        "max_review_loops": 3,
    },
    {
        "id": "deep-design",
        "name": "깊은 설계",
        "role_assignments": {},
        "role_models": {"plan": "opus", "build": "sonnet"},
        "approval_mode": "request_review",
        "fake": False,
        "max_review_loops": 3,
    },
    {
        "id": "demo",
        "name": "시연 모드",
        "role_assignments": {},
        "role_models": {},
        "approval_mode": "default",
        "fake": True,
        "max_review_loops": 3,
    },
]


def validate_model_name(name: str) -> str:
    # A leading "-" would be read as a CLI flag.
    if not isinstance(name, str) or not MODEL_NAME_RE.match(name) or name.startswith("-"):
        raise ValueError(f"invalid model name {name!r}")
    return name


def validate_role_models(role_models: dict[str, str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for stage, model in (role_models or {}).items():
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r} (expected one of {STAGES})")
        if model:  # "" = CLI default
            out[stage] = validate_model_name(model)
    return out


def validate_role_assignments(role_assignments: dict[str, str] | None) -> dict[str, str]:
    for stage, cli in (role_assignments or {}).items():
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r} (expected one of {STAGES})")
        if cli not in CLI_NAMES:
            raise ValueError(f"unknown cli {cli!r} (expected one of {CLI_NAMES})")
    return dict(role_assignments or {})


def validate_approval_mode(mode: str) -> str:
    if mode not in APPROVAL_MODES:
        raise ValueError(f"approval_mode must be one of {APPROVAL_MODES}, got {mode!r}")
    return mode


def validate_max_review_loops(value: int) -> int:
    low, high = MAX_REVIEW_LOOPS_RANGE
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"max_review_loops must be an integer in {low}..{high}, got {value!r}")
    return value


def validate_preset(data: dict[str, Any]) -> dict[str, Any]:
    """Normalized copy of a preset; ValueError on any invalid field."""
    preset_id = str(data.get("id", ""))
    if not PRESET_ID_RE.match(preset_id):
        raise ValueError(f"invalid preset id {preset_id!r}")
    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError("preset name is required")
    return {
        "id": preset_id,
        "name": name,
        "role_assignments": validate_role_assignments(data.get("role_assignments")),
        "role_models": validate_role_models(data.get("role_models")),
        "approval_mode": validate_approval_mode(data.get("approval_mode", "default")),
        "fake": bool(data.get("fake", False)),
        "max_review_loops": validate_max_review_loops(data.get("max_review_loops", 3)),
    }


class PresetStore:
    def __init__(self, vault_dir: Path) -> None:
        self.path = Path(vault_dir) / "presets.json"

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            self._save(DEFAULT_PRESETS)
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, presets: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def list_presets(self) -> list[dict[str, Any]]:
        return self._load()

    def get(self, preset_id: str) -> dict[str, Any] | None:
        return next((p for p in self._load() if p["id"] == preset_id), None)

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        preset = validate_preset(data)
        presets = self._load()
        if any(p["id"] == preset["id"] for p in presets):
            raise KeyError(preset["id"])
        self._save([*presets, preset])
        return preset

    def update(self, preset_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
        preset = validate_preset({**data, "id": preset_id})
        presets = self._load()
        if not any(p["id"] == preset_id for p in presets):
            return None
        self._save([preset if p["id"] == preset_id else p for p in presets])
        return preset

    def delete(self, preset_id: str) -> bool:
        presets = self._load()
        kept = [p for p in presets if p["id"] != preset_id]
        if len(kept) == len(presets):
            return False
        self._save(kept)
        return True
