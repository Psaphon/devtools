"""The sandbox-limits audit doc must list every volume the shipped compose mounts."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from dtl import make_ai_docker_compose

DOC = Path(__file__).parent.parent / "docs" / "sandbox-limits.md"

RADAR_HEADINGS = (
    "## Radar check 1: is the agent told what it may not reach?",
    "## Radar check 2: does anything push the agent to keep going or imply broad authority?",
    "## Radar check 3: does it have a way to report a gap instead of working around it?",
)


def _volume_host_sides(compose: str) -> list[str]:
    """Host side of every entry in the services' `volumes:` lists."""
    hosts: list[str] = []
    in_volumes = False
    for line in compose.splitlines():
        if re.fullmatch(r"    volumes:", line):
            in_volumes = True
        elif in_volumes and (m := re.fullmatch(r"      - (\S+)", line)):
            hosts.append(m.group(1).split(":")[0])
        else:
            in_volumes = False
    return hosts


def _table_text() -> str:
    text = DOC.read_text(encoding="utf-8")
    return "\n".join(ln for ln in text.splitlines() if ln.startswith("|"))


def test_compose_has_volumes_to_check():
    hosts = _volume_host_sides(make_ai_docker_compose("claude", "sonnet"))
    assert "../" in hosts
    assert "claude-data" in hosts


def test_every_compose_volume_is_in_the_doc_table():
    table = _table_text()
    missing = [
        h for h in _volume_host_sides(make_ai_docker_compose("claude", "sonnet")) if h not in table
    ]
    assert not missing, f"docs/sandbox-limits.md table does not list: {missing}"


def test_doc_has_the_three_radar_check_headings():
    headings = DOC.read_text(encoding="utf-8").splitlines()
    for heading in RADAR_HEADINGS:
        assert heading in headings, f"missing heading: {heading}"
