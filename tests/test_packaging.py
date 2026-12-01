"""Release consistency: one version everywhere, valid plugin manifests and skills."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import skyhound

ROOT = Path(__file__).resolve().parents[1]


def load(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def test_one_version_everywhere() -> None:
    version = skyhound.__version__
    plugin = load(".claude-plugin/plugin.json")
    market = load(".claude-plugin/marketplace.json")
    mcp = load(".mcp.json")
    assert plugin["version"] == version
    assert [p["version"] for p in market["plugins"]] == [version]
    args = mcp["mcpServers"]["skyhound"]["args"]
    assert f"skyhound=={version}" in args, "the plugin's MCP server must pin this version"


def test_plugin_and_marketplace_agree() -> None:
    plugin = load(".claude-plugin/plugin.json")
    market = load(".claude-plugin/marketplace.json")
    assert plugin["name"] == "skyhound"
    entry = market["plugins"][0]
    assert entry["name"] == plugin["name"] and entry["source"] == "./"
    assert market["owner"]["name"] and plugin["author"]["name"]


@pytest.mark.parametrize(
    "skill", sorted((ROOT / "skills").glob("*/SKILL.md")), ids=lambda p: p.parent.name
)
def test_skill_frontmatter(skill: Path) -> None:
    text = skill.read_text()
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert match, "SKILL.md must start with YAML frontmatter"
    fields = dict(line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)
    assert fields["name"].strip() == skill.parent.name
    assert len(fields["description"].strip()) > 50
    assert len(text.splitlines()) <= 160, "keep SKILL.md short; move detail to reference files"


def test_readme_renders_on_pypi() -> None:
    readme = (ROOT / "README.md").read_text()
    images = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme)
    assert images and all(i.startswith("https://") for i in images), (
        "PyPI needs absolute image URLs"
    )
