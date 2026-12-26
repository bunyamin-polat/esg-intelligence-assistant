"""The documents' links inside the repository lead somewhere: to a file, and to a heading of it."""

import re
import subprocess
from pathlib import Path

import pytest

from esg import paths
from esg.eval.registry import anchor

LINK = re.compile(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"")


def documents() -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=paths.ROOT, capture_output=True, text=True, check=False
    ).stdout.split()
    return [paths.ROOT / name for name in listed if (paths.ROOT / name).is_file()]


def headings(path: Path) -> set[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {anchor(line.lstrip("#").strip()) for line in lines if line.startswith("#")}


@pytest.mark.parametrize("path", documents(), ids=lambda p: p.name)
def test_every_link_inside_the_repository_leads_somewhere(path: Path) -> None:
    broken = []
    for match in LINK.finditer(path.read_text(encoding="utf-8")):
        link = match[1] or match[2]
        if re.match(r"[a-z]+:", link):
            continue  # another site
        name, _, heading = link.partition("#")
        target = (path.parent / name).resolve() if name else path
        if not target.exists() or (heading and heading not in headings(target)):
            broken.append(link)
    assert broken == []
