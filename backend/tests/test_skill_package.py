"""Keep the skill's one-line summary in step with the documents it summarizes."""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skills" / "cli-orchestra"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _skill_parts() -> tuple[str, str]:
    _, frontmatter, body = _read(SKILL_DIR / "SKILL.md").split("---\n", 2)
    return frontmatter, body


def _field(name: str) -> str:
    match = re.search(rf"^\s*{name}: (.+)$", _skill_parts()[0], re.MULTILINE)
    assert match, f"SKILL.md frontmatter has no {name}"
    return match.group(1).strip().strip('"')


def test_digest_matches_skill_documents():
    digest = hashlib.sha256(_skill_parts()[1].encode())
    for path in sorted((SKILL_DIR / "references").glob("*.md")):
        digest.update(f"\n{path.name}\n{_read(path)}".encode())
    expected = digest.hexdigest()[:12]
    assert _field("digest") == expected, (
        "The skill documents changed. Check that the description is still true, "
        f'then set metadata.digest to "{expected}" in SKILL.md.'
    )


def test_description_states_what_when_approval_and_limits():
    description = _field("description")
    assert len(description) <= 1024  # agentskills.io limit
    for phrase in (
        "Runs multi-step coding work",
        "Use when",
        "until the user approves",
        "Never commits",
        "read the full SKILL.md before",
    ):
        assert phrase in description


def test_versions_match():
    plugin = json.loads(_read(ROOT / ".claude-plugin" / "plugin.json"))
    market = json.loads(_read(ROOT / ".claude-plugin" / "marketplace.json"))
    assert {
        plugin["version"],
        market["metadata"]["version"],
        market["plugins"][0]["version"],
    } == {_field("version")}


def test_no_download_instructions():
    """Snyk W011 and W012 were raised for these in the 2026-12-11 package."""
    for path in SKILL_DIR.rglob("*.md"):
        text = _read(path).replace(_field("repository"), "")
        assert not re.search(r"https?://|git clone|pip install|\bcurl\b|\bwget\b", text), path
